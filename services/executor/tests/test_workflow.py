import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.contracts import EvidencePacket, EvidenceSourceType
from app.graph.workflow import ReportWorkflow
from app.index.chunking import Chunk
from app.index.retrieval import RetrievalHit
from app.llm.base import LLMRole

E1 = "11111111-1111-1111-1111-111111111111"
E2 = "22222222-2222-2222-2222-222222222222"


class FakeLLM:
    def __init__(self, citation: str = f"[ev:{E1}]") -> None:
        self.citation = citation

    async def complete(self, role, messages, *, json_mode=False, max_tokens=None):
        if role == LLMRole.PLANNER:
            return (
                '{"sections":[{"id":"s1","title":"效率现状","points":["实测"]},'
                '{"id":"s2","title":"风险","points":["失败案例"]}]}'
            )
        if role == LLMRole.CRITIC:
            return '{"supported":true,"reason":"证据充分","missing":[]}'
        return f"本章节的核心结论 {self.citation}。"

    async def stream(self, role, messages, *, max_tokens=None):
        if False:
            yield ""

    async def aclose(self):
        return None


class FakeTaskRepo:
    def __init__(self) -> None:
        self.evidence = [
            EvidencePacket(
                evidence_id=E1,
                task_id="t1",
                video_id="v1",
                modality="asr",
                text="AI 编程工具能提升效率",
                start_ms=1000,
                end_ms=2000,
                source_type=EvidenceSourceType.WHISPER,
                content_hash="h1",
            ),
            EvidencePacket(
                evidence_id=E2,
                task_id="t1",
                video_id="v2",
                modality="asr",
                text="AI 编程工具存在质量风险",
                start_ms=3000,
                end_ms=4000,
                source_type=EvidenceSourceType.WHISPER,
                content_hash="h2",
            ),
        ]

    async def list_evidence(self, task_id, limit=500):
        return self.evidence


class FakeIndex:
    async def search(self, task_id, query, top_k=6):
        return [
            RetrievalHit(
                chunk=Chunk(
                    chunk_id="c1",
                    task_id="t1",
                    video_id="v1",
                    text="AI 编程工具能提升效率",
                    start_ms=1000,
                    end_ms=2000,
                    evidence_ids=(E1,),
                    modalities=("asr",),
                    content_hash="ch1",
                ),
                score=0.9,
            )
        ]


def _workflow(llm=None):
    return ReportWorkflow(
        llm=llm or FakeLLM(),
        index_service=FakeIndex(),  # type: ignore[arg-type]
        task_repository=FakeTaskRepo(),  # type: ignore[arg-type]
        settings=__import__("app.core.config", fromlist=["Settings"]).Settings(
            _env_file=None, llm_provider="mock"
        ),
    )


@pytest.mark.asyncio
async def test_workflow_hitl_and_citations():
    graph = _workflow().build(MemorySaver())
    config = {"configurable": {"thread_id": "t1"}}
    first = await graph.ainvoke({"task_id": "t1"}, config)
    assert "__interrupt__" in first
    assert len(first["outline"]) == 2

    final = await graph.ainvoke(Command(resume={"outline": first["outline"]}), config)
    assert len(final["claims"]) == 2
    assert final["citation_stats"]["citations_valid"] >= 2
    assert final["citation_stats"]["citations_invalid"] == 0
    assert final["report_markdown"].startswith("## 效率现状")
    assert final["ledger"]


@pytest.mark.asyncio
async def test_fast_mode_parallel_report():
    graph = _workflow().build(MemorySaver())
    config = {"configurable": {"thread_id": "t-fast"}}
    first = await graph.ainvoke({"task_id": "t1", "mode": "fast"}, config)
    assert "__interrupt__" in first
    final = await graph.ainvoke(
        Command(resume={"outline": first["outline"]}), config
    )
    assert final["citation_stats"]["citations_valid"] >= 2
    assert final["report_markdown"].startswith("## 效率现状")
    assert final["ledger"]


@pytest.mark.asyncio
async def test_invalid_citation_is_removed():
    graph = _workflow(FakeLLM("[ev:deadbeef-dead-dead-dead-deaddeadbeef]")).build(MemorySaver())
    config = {"configurable": {"thread_id": "t2"}}
    first = await graph.ainvoke({"task_id": "t1"}, config)
    final = await graph.ainvoke(Command(resume={"outline": first["outline"]}), config)
    assert final["citation_stats"]["citations_invalid"] == 2
    assert all("[ev:deadbeef-dead-dead-dead-deaddeadbeef]" not in claim["text"] for claim in final["claims"])
    assert any("无效引用" in warning for warning in final["warnings"])


class FakeReportRepo:
    def __init__(self):
        self.saved = None

    async def save_report(self, **kwargs):
        self.saved = kwargs


class StreamingTaskRepo(FakeTaskRepo):
    def __init__(self):
        super().__init__()
        self.status = "PLANNING"
        self.transitions = []

    async def get_task(self, task_id):
        return {"id": task_id, "status": self.status}

    async def transition(self, task_id, from_status, to_status, **kwargs):
        self.transitions.append((from_status, to_status))
        self.status = to_status
        return True


@pytest.mark.asyncio
async def test_stream_resume_emits_sse_events():
    from app.graph.service import ReportService

    report_repo = FakeReportRepo()
    tasks = StreamingTaskRepo()
    service = ReportService(
        workflow=_workflow(),
        task_repository=tasks,  # type: ignore[arg-type]
        report_repository=report_repo,  # type: ignore[arg-type]
        checkpointer=MemorySaver(),
    )
    started = await service.start("t1")
    events = [
        event
        async for event in service.stream_resume(
            "t1", outline=started["outline"]
        )
    ]
    text = "".join(events)
    assert "event: token" in text
    assert "event: done" in text
    assert report_repo.saved is not None


class ConflictLLM(FakeLLM):
    async def complete(self, role, messages, *, json_mode=False, max_tokens=None):
        if role == LLMRole.PLANNER:
            return (
                '{"sections":[{"id":"s1","title":"乐观观点","points":["增速"]},'
                '{"id":"s2","title":"谨慎观点","points":["风险"]}]}'
            )
        if role == LLMRole.CRITIC:
            return '{"supported":true,"reason":"ok","missing":[]}'
        text = messages[-1].content
        if "乐观观点" in text:
            return f"该行业增速将达到 10% [ev:{E1}]。"
        return f"该行业增速将下降到 3% [ev:{E2}]。"


class FakeIndexBoth(FakeIndex):
    async def search(self, task_id, query, top_k=6):
        return [
            RetrievalHit(
                chunk=Chunk(
                    chunk_id="c1",
                    task_id="t1",
                    video_id="v1",
                    text="证据",
                    start_ms=1000,
                    end_ms=2000,
                    evidence_ids=(E1, E2),
                    modalities=("asr",),
                    content_hash="ch1",
                ),
                score=0.9,
            )
        ]


@pytest.mark.asyncio
async def test_multi_video_conflict_end_to_end():
    workflow = ReportWorkflow(
        llm=ConflictLLM(),  # type: ignore[arg-type]
        index_service=FakeIndexBoth(),  # type: ignore[arg-type]
        task_repository=FakeTaskRepo(),  # type: ignore[arg-type]
        settings=__import__("app.core.config", fromlist=["Settings"]).Settings(
            _env_file=None, llm_provider="mock"
        ),
    )
    graph = workflow.build(MemorySaver())
    config = {"configurable": {"thread_id": "t-conflict"}}
    first = await graph.ainvoke({"task_id": "t1"}, config)
    final = await graph.ainvoke(Command(resume={"outline": first["outline"]}), config)
    assert len(final["conflicts"]) == 1
    assert final["conflicts"][0]["type"] == "numeric_mismatch"
    assert any(entry["support_relation"] == "rebut" for entry in final["ledger"])


# ---------- 主动反证检索：把「11 来源仍 0 冲突」变成可兑现 ----------

E3 = "33333333-3333-3333-3333-333333333333"
E4 = "44444444-4444-4444-4444-444444444444"


class OneSidedLLM(FakeLLM):
    """只写「乐观」结论：正文里不存在与它对立的 claim。

    模拟真实场景：Writer 每章只看到同立场 top-k 证据，于是
    detect_conflicts 两两比较永远撞不出跨来源分歧。
    """

    async def complete(self, role, messages, *, json_mode=False, max_tokens=None):
        if role == LLMRole.PLANNER:
            return '{"sections":[{"id":"s1","title":"效率现状","points":["实测"]}]}'
        if role == LLMRole.CRITIC:
            return '{"supported":true,"reason":"ok","missing":[]}'
        return f"AI 编程工具能提升开发效率，实测提升约 30% [ev:{E1}]。"


class CounterEvidenceRepo(FakeTaskRepo):
    """v1 是正文引用的支持证据；v2 有两条未被正文引用的反证。"""

    def __init__(self):
        super().__init__()
        self.evidence = [
            EvidencePacket(
                evidence_id=E1, task_id="t1", video_id="v1", modality="asr",
                text="AI 编程工具能提升开发效率，实测提升约 30%",
                start_ms=1000, end_ms=2000,
                source_type=EvidenceSourceType.WHISPER, content_hash="h1",
            ),
            EvidencePacket(
                evidence_id=E3, task_id="t1", video_id="v2", modality="asr",
                text="AI 编程工具反而降低开发效率，实测下降约 5%，存在质量风险",
                start_ms=3000, end_ms=4000,
                source_type=EvidenceSourceType.WHISPER, content_hash="h3",
            ),
            EvidencePacket(
                evidence_id=E4, task_id="t1", video_id="v3", modality="asr",
                text="有测评认为效率提升被夸大，实际提升仅约 8%",
                start_ms=5000, end_ms=6000,
                source_type=EvidenceSourceType.WHISPER, content_hash="h4",
            ),
        ]


@pytest.mark.asyncio
async def test_counter_evidence_turns_zero_conflicts_into_positive():
    """核心兑现：无对立 claim 的单边研报，反证检索仍产出跨来源冲突。"""
    settings = __import__("app.core.config", fromlist=["Settings"]).Settings(
        _env_file=None, llm_provider="mock"
    )

    def build(enabled: bool):
        return ReportWorkflow(
            llm=OneSidedLLM(),  # type: ignore[arg-type]
            index_service=FakeIndex(),  # type: ignore[arg-type]
            task_repository=CounterEvidenceRepo(),  # type: ignore[arg-type]
            settings=settings.model_copy(update={"report_counter_evidence_enabled": enabled}),
        ).build(MemorySaver())

    # 关掉开关：维持旧行为，0 冲突（作为对照基线）。
    graph_off = build(False)
    config_off = {"configurable": {"thread_id": "t-counter-off"}}
    first_off = await graph_off.ainvoke({"task_id": "t1"}, config_off)
    off = await graph_off.ainvoke(Command(resume={"outline": first_off["outline"]}), config_off)
    assert off["conflicts"] == []

    # 打开开关：反证检索在其他视频里找到反驳证据，产出 conflict + rebut/mixed。
    graph_on = build(True)
    config_on = {"configurable": {"thread_id": "t-counter-on"}}
    first_on = await graph_on.ainvoke({"task_id": "t1"}, config_on)
    on = await graph_on.ainvoke(Command(resume={"outline": first_on["outline"]}), config_on)
    assert len(on["conflicts"]) >= 1
    assert any(
        conflict.get("origin") == "counter_evidence" for conflict in on["conflicts"]
    )
    assert any(entry["support_relation"] in {"rebut", "mixed"} for entry in on["ledger"])
    assert any(claim.get("origin") == "counter_evidence" for claim in on["claims"])
    assert any("反证检索发现" in w for w in on["warnings"])
    # 反证 claim 引用的必须是真实存在、且来自其他视频的证据。
    evidence_ids = {item.evidence_id for item in CounterEvidenceRepo().evidence}
    for claim in on["claims"]:
        if claim.get("origin") == "counter_evidence":
            assert set(claim["evidence_ids"]) <= evidence_ids


# ---------- 引用忠实度前置 guard（P9-005） ----------

class GuardLLM(FakeLLM):
    """一章里混合：带引用的支撑句、无引用事实句、加粗标题、元陈述。"""

    async def complete(self, role, messages, *, json_mode=False, max_tokens=None):
        if role == LLMRole.PLANNER:
            return '{"sections":[{"id":"s1","title":"效率现状","points":["实测"]}]}'
        if role == LLMRole.CRITIC:
            return '{"supported":true,"reason":"ok","missing":[]}'
        return (
            "**核心结论**" + chr(10)
            + f"AI 编程工具能提升效率 [ev:{E1}]。" + chr(10)
            + "该工具还会显著降低企业的长期运维开支。" + chr(10)
            + "关于长期耐久性，现有证据不足，无法进一步展开。"
        )


@pytest.mark.asyncio
async def test_citation_guard_downgrades_unbound_sentence_and_keeps_body():
    settings = __import__("app.core.config", fromlist=["Settings"]).Settings(
        _env_file=None, llm_provider="mock"
    )

    def build(enabled: bool):
        return ReportWorkflow(
            llm=GuardLLM(),  # type: ignore[arg-type]
            index_service=FakeIndex(),  # type: ignore[arg-type]
            task_repository=FakeTaskRepo(),  # type: ignore[arg-type]
            settings=settings.model_copy(
                update={"report_citation_guard_enabled": enabled}
            ),
        ).build(MemorySaver())

    graph_on = build(True)
    config = {"configurable": {"thread_id": "t-guard-on"}}
    first = await graph_on.ainvoke({"task_id": "t1"}, config)
    on = await graph_on.ainvoke(Command(resume={"outline": first["outline"]}), config)

    body = on["drafts"]["s1"]
    assert "AI 编程工具能提升效率" in body          # 有支撑句保留
    assert "**核心结论**" in body                    # 标题保留（不删成骨架）
    assert "现有证据不足" in body                    # 诚实话术保留
    assert "降低企业的长期运维开支" not in body     # 无引用事实句硬降级
    assert any("未绑定" in gap["reason"] for gap in on["gaps"])
    assert any("gap-" in gap["claim_id"] for gap in on["gaps"])
    # 标题 / 元陈述不应被抽成 claim 虚增 unsupported
    assert not any("核心结论" in c["text"] for c in on["claims"])
    assert not any("证据不足" in c["text"] for c in on["claims"])
    assert any("引用" in w for w in on["warnings"])

    graph_off = build(False)
    config_off = {"configurable": {"thread_id": "t-guard-off"}}
    first_off = await graph_off.ainvoke({"task_id": "t1"}, config_off)
    off = await graph_off.ainvoke(
        Command(resume={"outline": first_off["outline"]}), config_off
    )
    # 关闭时 enforce_citations 仍会删无引用句，但 guard 的 gaps 为空。
    assert off["gaps"] == []


class FailingCriticLLM(FakeLLM):
    async def complete(self, role, messages, *, json_mode=False, max_tokens=None):
        if role == LLMRole.CRITIC:
            raise RuntimeError("LLM 连接被重置")
        return await super().complete(role, messages, json_mode=json_mode, max_tokens=max_tokens)


@pytest.mark.asyncio
async def test_critic_failure_is_not_silently_accepted():
    workflow = ReportWorkflow(
        llm=FailingCriticLLM(),  # type: ignore[arg-type]
        index_service=FakeIndex(),  # type: ignore[arg-type]
        task_repository=FakeTaskRepo(),  # type: ignore[arg-type]
        settings=__import__("app.core.config", fromlist=["Settings"]).Settings(
            _env_file=None, llm_provider="mock"
        ),
    )
    graph = workflow.build(MemorySaver())
    config = {"configurable": {"thread_id": "t-critic-fail"}}
    first = await graph.ainvoke({"task_id": "t1"}, config)
    final = await graph.ainvoke(Command(resume={"outline": first["outline"]}), config)
    assert any("证据审查未通过" in w for w in final["warnings"])
    # 不再伪装成「证据充分」，由确定性 guard 兜底，研报仍能产出。
    assert final["report_markdown"]
    assert not any("critic 失败，放行" in w for w in final["warnings"])
