"""跨任务素材复用的纯决策层。

设计边界
--------
- 本模块**不碰数据库、不碰网络**，只做「哪些视频该复用 / 该解析 / 该跳过」的判定，
  以及把别的任务的证据包复制成本任务可用对象。这样核心规则可以完全离线回归。
- 复用身份是 ``(source, source_video_id, page)``：同一视频的不同分页（如 B站 /p2）
  视为不同素材；URL 的冗余参数、大小写差异由 `SourceRegistry.normalize` 先消掉。
- 复制证据时**生成新的 evidence_id**，保留 text/时间戳/模态/content_hash。
  不共享 id 的原因：研报的 claims / ledger / citations 按 task_id 隔离，
  共享 id 会让两个任务的账本互相污染；content_hash 保留则让
  ``ON CONFLICT (video_id, content_hash)`` 继续保证重复追加幂等。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.contracts import EvidencePacket, VideoRef

MaterialKey = tuple[str, str, int]


def material_key(ref: VideoRef | dict) -> MaterialKey:
    """源视频的稳定身份，忽略 URL 形式差异。"""
    if isinstance(ref, VideoRef):
        return (str(ref.source.value), ref.source_video_id, ref.page)
    source = ref.get("source")
    return (
        str(source.value if hasattr(source, "value") else source),
        str(ref["source_video_id"]),
        int(ref.get("page", 1) or 1),
    )


@dataclass
class AppendPlan:
    """一次追加的分类结果；to_add 是需要写回 input_json 的视频。"""

    to_add: list[VideoRef] = field(default_factory=list)
    already_present: list[VideoRef] = field(default_factory=list)
    reusable: list[VideoRef] = field(default_factory=list)
    to_parse: list[VideoRef] = field(default_factory=list)
    duplicate_in_batch: list[VideoRef] = field(default_factory=list)

    @property
    def has_work(self) -> bool:
        return bool(self.to_add)

    def summary(self) -> dict:
        return {
            "added": len(self.to_add),
            "already_present": len(self.already_present),
            "reused": len(self.reusable),
            "to_parse": len(self.to_parse),
            "duplicate_in_batch": len(self.duplicate_in_batch),
        }


def plan_append(
    existing: list[VideoRef | dict],
    incoming: list[VideoRef],
    reusable_keys: set[MaterialKey],
) -> AppendPlan:
    """把待追加视频分成四类：本任务已有 / 批内重复 / 可复用 / 需要解析。

    ``reusable_keys`` 由仓储层按「其它任务已解析过同一源视频」查询得到；
    传入空集合时本模块退化为纯去重，便于单测与缓存未启用时复用。
    """
    plan = AppendPlan()
    existing_keys = {material_key(ref) for ref in existing}
    seen: set[MaterialKey] = set()

    for ref in incoming:
        key = material_key(ref)
        if key in existing_keys:
            plan.already_present.append(ref)
            continue
        if key in seen:
            plan.duplicate_in_batch.append(ref)
            continue
        seen.add(key)
        plan.to_add.append(ref)
        if key in reusable_keys:
            plan.reusable.append(ref)
        else:
            plan.to_parse.append(ref)
    return plan


def clone_evidence(
    packets: list[EvidencePacket],
    *,
    task_id: str,
    video_id: str,
) -> list[EvidencePacket]:
    """把 donor 任务的证据复制成本任务的证据（新 id，内容与时间戳不变）。"""
    return [
        EvidencePacket(
            task_id=task_id,
            video_id=video_id,
            modality=packet.modality,
            text=packet.text,
            raw_text=packet.raw_text,
            start_ms=packet.start_ms,
            end_ms=packet.end_ms,
            frame_ref=packet.frame_ref,
            confidence=packet.confidence,
            source_type=packet.source_type,
            content_hash=packet.content_hash,
        )
        for packet in packets
    ]
