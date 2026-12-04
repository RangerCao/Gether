"""索引服务：幂等构建与就绪等待。"""

from __future__ import annotations

import asyncio

import pytest

from app.contracts import EvidencePacket, EvidenceSourceType
from app.core.config import Settings
from app.index.service import IndexService


def _setting() -> Settings:
    return Settings(
        _env_file=None,
        llm_provider="mock",
        embedding_provider="mock",
        embedding_dim=8,
        chunk_target_chars=60,
        chunk_max_chars=100,
        chunk_overlap_chars=10,
    )


def _packet(index: int, text: str) -> EvidencePacket:
    return EvidencePacket(
        evidence_id=f"{index:08d}-1111-1111-1111-111111111111",
        task_id="t1",
        video_id="v1",
        modality="asr",
        text=text,
        start_ms=index * 1000,
        end_ms=index * 1000 + 900,
        source_type=EvidenceSourceType.WHISPER,
        content_hash=f"h{index}",
    )


class FakeTaskRepository:
    def __init__(self, evidence: list[EvidencePacket]) -> None:
        self.evidence = evidence

    async def list_evidence(self, task_id: str, limit: int = 500):
        return self.evidence

    async def count_evidence(self, task_id: str) -> int:
        return len(self.evidence)


class FakeChunkRepository:
    def __init__(self) -> None:
        self.rows: dict[str, int] = {}
        self.replace_calls = 0

    async def count_chunks(self, task_id: str) -> int:
        return self.rows.get(task_id, 0)

    async def replace_chunks(self, task_id: str, chunks, embeddings):
        self.replace_calls += 1
        self.rows[task_id] = len(chunks)
        return len(chunks)


class FakeEmbedder:
    def __init__(self) -> None:
        self.document_calls = 0

    async def embed_documents(self, texts: list[str]):
        self.document_calls += 1
        return [[0.1] * 8 for _ in texts]

    async def embed_query(self, text: str):
        return [0.1] * 8

    async def aclose(self) -> None:
        return None


def _service(embedder: FakeEmbedder | None = None):
    evidence = [
        _packet(1, "AI 编程工具能提升效率"),
        _packet(2, "但返工成本吃掉了收益"),
        _packet(3, "建议只用来写测试和样板代码"),
    ]
    chunks = FakeChunkRepository()
    embedder = embedder or FakeEmbedder()
    service = IndexService(
        settings=_setting(),
        task_repository=FakeTaskRepository(evidence),  # type: ignore[arg-type]
        chunk_repository=chunks,  # type: ignore[arg-type]
        embedder=embedder,  # type: ignore[arg-type]
    )
    return service, chunks, embedder


@pytest.mark.asyncio
async def test_index_task_is_idempotent():
    service, chunks, embedder = _service()
    first = await service.index_task("t1")
    assert first["chunk_count"] >= 1
    assert first["inserted"] >= 1
    assert chunks.replace_calls == 1

    second = await service.index_task("t1")
    assert second["skipped"] is True
    assert second["chunk_count"] == first["chunk_count"]
    assert chunks.replace_calls == 1
    assert embedder.document_calls == 1


@pytest.mark.asyncio
async def test_concurrent_index_build_embeds_once():
    service, chunks, embedder = _service()
    await asyncio.gather(
        service.index_task("t1"),
        service.index_task("t1"),
        service.index_task("t1"),
    )
    assert chunks.replace_calls == 1
    assert embedder.document_calls == 1


@pytest.mark.asyncio
async def test_wait_until_ready_after_build():
    service, _, _ = _service()
    assert await service.wait_until_ready("t1", timeout=0.01) is False
    await service.index_task("t1")
    assert await service.wait_until_ready("t1", timeout=0.01) is True

@pytest.mark.asyncio
async def test_wait_until_ready_waits_for_background_index_start():
    service, _, _ = _service()

    async def build_later():
        await asyncio.sleep(0.05)
        await service.index_task("t1")

    task = asyncio.create_task(build_later())
    assert await service.wait_until_ready("t1", timeout=0.5) is True
    await task
