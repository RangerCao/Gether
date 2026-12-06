"""分支4：跨任务素材复用与增量追加的离线回归（不依赖数据库）。"""

from __future__ import annotations

import pytest

from app.contracts import (
    EvidencePacket,
    EvidenceSourceType,
    Modality,
    VideoRef,
    VideoSourceName,
)
from app.ingest.material_reuse import clone_evidence, material_key, plan_append
from app.services.append_service import AppendService
from app.services.parse_service import InvalidTaskState


def make_ref(video_id: str = "BV1", page: int = 1, url: str | None = None) -> VideoRef:
    return VideoRef(
        source=VideoSourceName.BILIBILI,
        source_video_id=video_id,
        page=page,
        url=url or f"https://www.bilibili.com/video/{video_id}",
    )


def make_packet(text: str = "这条视频提到效率提升", hash_suffix: str = "a") -> EvidencePacket:
    return EvidencePacket(
        task_id="donor-task",
        video_id="donor-video",
        modality=Modality.ASR,
        text=text,
        raw_text=text,
        start_ms=1_000,
        end_ms=2_000,
        frame_ref=None,
        confidence=0.9,
        source_type=EvidenceSourceType.WHISPER,
        content_hash=f"hash-{hash_suffix}",
    )


# ---------- 纯决策层 ----------


def test_material_key_ignores_url_form_and_keeps_page():
    a = make_ref("BV1", url="https://www.bilibili.com/video/BV1?spm_id_from=333")
    b = make_ref("BV1", url="https://b23.tv/BV1")
    p2 = make_ref("BV1", page=2)
    assert material_key(a) == material_key(b) == ("bilibili", "BV1", 1)
    assert material_key(p2) == ("bilibili", "BV1", 2)
    assert material_key(p2) != material_key(a)
    # 仓储层返回的是 dict（list_videos 的结果），口径要一致
    assert material_key({"source": "bilibili", "source_video_id": "BV1", "page": 1}) == material_key(a)


def test_plan_append_dedups_existing_and_in_batch():
    existing = [{"source": "bilibili", "source_video_id": "BV1", "page": 1}]
    incoming = [make_ref("BV1"), make_ref("BV2"), make_ref("BV2"), make_ref("BV3", page=2)]
    plan = plan_append(existing, incoming, set())
    assert plan.summary() == {
        "added": 2,
        "already_present": 1,
        "reused": 0,
        "to_parse": 2,
        "duplicate_in_batch": 1,
    }
    assert [r.source_video_id for r in plan.to_add] == ["BV2", "BV3"]
    assert plan.has_work is True


def test_plan_append_splits_reusable_and_new():
    incoming = [make_ref("BV1"), make_ref("BV2"), make_ref("BV3")]
    reusable = {("bilibili", "BV1", 1), ("bilibili", "BV3", 1)}
    plan = plan_append([], incoming, reusable)
    assert [r.source_video_id for r in plan.reusable] == ["BV1", "BV3"]
    assert [r.source_video_id for r in plan.to_parse] == ["BV2"]
    assert len(plan.to_add) == 3


def test_plan_append_without_cache_degrades_to_full_parse():
    plan = plan_append([], [make_ref("BV1"), make_ref("BV2")], set())
    assert plan.summary()["reused"] == 0
    assert plan.summary()["to_parse"] == 2


def test_plan_append_empty_incoming_has_no_work():
    plan = plan_append([], [], {("bilibili", "BV1", 1)})
    assert plan.has_work is False
    assert plan.summary()["added"] == 0


def test_clone_evidence_new_ids_but_same_content():
    donors = [make_packet("第一条", "a"), make_packet("第二条", "b")]
    cloned = clone_evidence(donors, task_id="target-task", video_id="target-video")
    assert len(cloned) == 2
    assert {p.evidence_id for p in cloned}.isdisjoint({p.evidence_id for p in donors})
    assert len({p.evidence_id for p in cloned}) == 2
    assert all(p.task_id == "target-task" and p.video_id == "target-video" for p in cloned)
    assert [p.text for p in cloned] == ["第一条", "第二条"]
    assert [p.content_hash for p in cloned] == ["hash-a", "hash-b"]
    assert [(p.start_ms, p.end_ms) for p in cloned] == [(1_000, 2_000)] * 2
    assert all(p.created_at is None for p in cloned)


def test_clone_evidence_empty():
    assert clone_evidence([], task_id="t", video_id="v") == []


# ---------- 编排层（fake 仓储，无 DB） ----------


class FakeRepository:
    def __init__(
        self,
        *,
        status: str = "DONE",
        existing: list[dict] | None = None,
        reusable_keys: set[tuple[str, str, int]] | None = None,
        evidence: dict[tuple[str, str, int], list[EvidencePacket]] | None = None,
        input_json: dict | None = None,
    ) -> None:
        self.task = {
            "id": "task-1",
            "status": status,
            "input_json": input_json or {"videos": [], "mode": "quality"},
        }
        self.existing = existing or []
        self.keys = reusable_keys or set()
        self.evidence = evidence or {}
        self.inserted: list[EvidencePacket] = []
        self.upserted: list[VideoRef] = []
        self.reopen_payload: dict | None = None
        self.reopen_calls = 0

    async def get_task(self, task_id):
        return self.task

    async def list_videos(self, task_id):
        return self.existing

    async def reusable_material_keys(self, exclude_task_id, limit=5000):
        return self.keys

    async def upsert_video(self, task_id, ref):
        self.upserted.append(ref)
        return f"video-{ref.source_video_id}-{ref.page}"

    async def find_reusable_evidence(
        self, *, source, source_video_id, page, exclude_task_id, limit=2000
    ):
        return self.evidence.get((source, source_video_id, page), [])

    async def insert_evidence(self, packets):
        self.inserted.extend(packets)
        return len(packets)

    async def reopen_for_append(self, task_id, input_json):
        self.reopen_calls += 1
        self.reopen_payload = input_json
        return True


class FakeSources:
    def __init__(self, mapping: dict[str, VideoRef]) -> None:
        self.mapping = mapping

    async def normalize(self, url):
        return self.mapping[url]


@pytest.mark.asyncio
async def test_append_no_new_video_keeps_state_untouched():
    repo = FakeRepository(existing=[{"source": "bilibili", "source_video_id": "BV1", "page": 1}])
    service = AppendService(repository=repo, sources=FakeSources({"u1": make_ref("BV1")}))
    result = await service.prepare("task-1", ["u1"])
    assert result["changed"] is False
    assert result["status"] == "DONE"
    assert repo.reopen_calls == 0
    assert repo.inserted == []


@pytest.mark.asyncio
async def test_append_reuses_donor_evidence_and_reopens():
    key = ("bilibili", "BV1", 1)
    repo = FakeRepository(
        reusable_keys={key},
        evidence={key: [make_packet("甲", "a"), make_packet("乙", "b")]},
        input_json={"videos": [{"source": "bilibili", "source_video_id": "BV0", "page": 1}], "mode": "quality"},
    )
    service = AppendService(repository=repo, sources=FakeSources({"u1": make_ref("BV1")}))
    result = await service.prepare("task-1", ["u1"])

    assert result["changed"] is True
    assert result["status"] == "PENDING"
    assert result["reused"] == 1 and result["to_parse"] == 0
    assert result["reused_evidence"] == 2
    assert len(repo.inserted) == 2
    assert all(p.task_id == "task-1" for p in repo.inserted)
    assert all(p.video_id == "video-BV1-1" for p in repo.inserted)
    assert repo.reopen_calls == 1
    assert repo.reopen_payload["mode"] == "quality"
    assert len(repo.reopen_payload["videos"]) == 2
    assert repo.reopen_payload["videos"][-1]["source_video_id"] == "BV1"


@pytest.mark.asyncio
async def test_append_donor_without_evidence_falls_back_to_parse():
    key = ("bilibili", "BV1", 1)
    repo = FakeRepository(reusable_keys={key}, evidence={})
    service = AppendService(repository=repo, sources=FakeSources({"u1": make_ref("BV1")}))
    result = await service.prepare("task-1", ["u1"])
    assert result["parse_fallback"] == 1
    assert result["reused_evidence"] == 0
    # 视频仍写回 input_json，parse_task 会因为该 video 无证据而真正解析它
    assert repo.reopen_payload["videos"][-1]["source_video_id"] == "BV1"


@pytest.mark.asyncio
async def test_append_new_video_goes_to_parse_without_upsert():
    repo = FakeRepository(reusable_keys=set())
    service = AppendService(repository=repo, sources=FakeSources({"u1": make_ref("BV9")}))
    result = await service.prepare("task-1", ["u1"])
    assert result["to_parse"] == 1 and result["reused"] == 0
    assert result["reused_evidence"] == 0
    assert repo.upserted == []
    assert repo.inserted == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["DONE", "PLANNING", "FAILED"])
async def test_append_allowed_statuses(status):
    repo = FakeRepository(status=status)
    service = AppendService(repository=repo, sources=FakeSources({"u1": make_ref("BV1")}))
    result = await service.prepare("task-1", ["u1"])
    assert result["changed"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["PENDING", "PARSING", "GENERATING", "CANCELLED"])
async def test_append_rejects_active_or_terminal_states(status):
    repo = FakeRepository(status=status)
    service = AppendService(repository=repo, sources=FakeSources({"u1": make_ref("BV1")}))
    with pytest.raises(InvalidTaskState):
        await service.prepare("task-1", ["u1"])
    assert repo.reopen_calls == 0


@pytest.mark.asyncio
async def test_append_rejects_empty_input():
    repo = FakeRepository()
    service = AppendService(repository=repo, sources=FakeSources({}))
    with pytest.raises(ValueError, match="至少提交一个视频链接"):
        await service.prepare("task-1", [])
