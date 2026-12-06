"""增量追加视频编排：跨任务复用已解析素材，只解析真正的新视频。

流程
----
1. 归一化输入 → 与本任务已有视频、批内重复做去重；
2. 查询「其它任务已解析过同一源视频」的身份集合；
3. 命中的视频：在本任务建 video 记录，复制 donor 证据（新 id、保留时间戳与 hash）；
4. 未命中（或 donor 证据为空）的视频：留在 `input_json.videos`，交给既有
   `ParseService.parse_task` 解析 —— 它对已有证据的视频会跳过，天然只跑增量；
5. 用专用 `reopen_for_append` 把任务放回 PENDING，随后由路由层触发
   解析 + `index_task(force=True)` 重建索引，最终回到 PLANNING 供用户重新生成研报。

不做的事：不共享 evidence_id（避免跨任务账本污染）、不删旧研报
（旧报告仍在，用户重新生成后覆盖）、不放宽通用任务状态机。
"""

from __future__ import annotations

from typing import Any

from app.contracts import VideoRef
from app.ingest.material_reuse import clone_evidence, plan_append
from app.repository import TaskRepository
from app.services.parse_service import InvalidTaskState, TaskNotFound


class AppendService:
    """允许追加的状态：研报已完成、已解析待生成、或失败可重试。"""

    ALLOWED_STATUSES = frozenset({"DONE", "PLANNING", "FAILED"})

    def __init__(self, *, repository: TaskRepository, sources: Any) -> None:
        self.repository = repository
        self.sources = sources

    async def prepare(self, task_id: str, urls: list[str]) -> dict[str, Any]:
        cleaned = [url.strip() for url in urls if url and url.strip()]
        if not cleaned:
            raise ValueError("至少提交一个视频链接")
        refs: list[VideoRef] = [await self.sources.normalize(url) for url in cleaned]

        task = await self.repository.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        status = task["status"]
        if status not in self.ALLOWED_STATUSES:
            raise InvalidTaskState(
                f"任务当前状态为 {status}，不能追加视频（仅 DONE/PLANNING/FAILED 可追加）"
            )

        existing = await self.repository.list_videos(task_id)
        reusable_keys = await self.repository.reusable_material_keys(task_id)
        plan = plan_append(existing, refs, reusable_keys)
        if not plan.has_work:
            return {
                "task_id": task_id,
                "changed": False,
                "status": status,
                "reused_evidence": 0,
                **plan.summary(),
            }

        reused_evidence = 0
        parse_fallback = 0
        for ref in plan.reusable:
            video_id = await self.repository.upsert_video(task_id, ref)
            packets = await self.repository.find_reusable_evidence(
                source=ref.source.value,
                source_video_id=ref.source_video_id,
                page=ref.page,
                exclude_task_id=task_id,
            )
            if not packets:
                # 缓存探测与取证据之间可能发生删除；降级为重新解析，不静默丢视频。
                parse_fallback += 1
                continue
            reused_evidence += await self.repository.insert_evidence(
                clone_evidence(packets, task_id=task_id, video_id=video_id)
            )

        input_json = dict(task.get("input_json") or {})
        original_videos = list(input_json.get("videos") or [])
        input_json["videos"] = original_videos + [
            ref.model_dump(mode="json") for ref in plan.to_add
        ]
        if not await self.repository.reopen_for_append(task_id, input_json):
            raise InvalidTaskState("任务状态已被其他请求修改，追加未完成")

        return {
            "task_id": task_id,
            "changed": True,
            "status": "PENDING",
            "reused_evidence": reused_evidence,
            "parse_fallback": parse_fallback,
            **plan.summary(),
        }
