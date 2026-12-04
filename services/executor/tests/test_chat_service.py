from __future__ import annotations

import pytest

from app.core.config import Settings
from app.llm.base import LLMRole
from app.services.chat_service import ChatError, ReportChatService


class FakeTaskRepo:
    def __init__(self, status: str = "DONE") -> None:
        self.status = status

    async def get_task(self, task_id: str):
        return {
            "id": task_id,
            "status": self.status,
            "input_json": {
                "question": "AI 编程工具真的能提升效率吗？",
                "kind": "single_video",
                "video_meta": {"title": "测试视频"},
            },
        }


class FakeReportRepo:
    async def get_report(self, task_id: str):
        return {
            "task_id": task_id,
            "sections": [
                {
                    "order_no": 1,
                    "title": "一句话结论",
                    "content_md": "这个结论依赖一项实验 [ev:11111111-1111-1111-1111-111111111111]。",
                    "status": "DONE",
                }
            ],
            "claims": [
                {
                    "claim_id": "c1",
                    "section_id": "s1",
                    "text": "这个结论依赖一项实验",
                    "evidence_ids": ["11111111-1111-1111-1111-111111111111"],
                }
            ],
            "ledger": [],
            "conflicts": [],
            "citations": [
                {
                    "evidence_id": "11111111-1111-1111-1111-111111111111",
                    "start_ms": 1000,
                    "end_ms": 3000,
                    "quote": "实验证据",
                    "source_video_id": "BV1test",
                    "source": "bilibili",
                    "url": "https://www.bilibili.com/video/BV1test",
                }
            ],
        }


class FakeLLM:
    def __init__(self) -> None:
        self.messages = []

    async def complete(self, role, messages, *, json_mode=False, max_tokens=None):
        self.messages = messages
        assert role == LLMRole.WRITER
        return "研报中的结论来自一项实验 [ev:11111111-1111-1111-1111-111111111111]。"


@pytest.mark.asyncio
async def test_chat_answers_from_report_and_returns_valid_citations():
    llm = FakeLLM()
    service = ReportChatService(
        llm=llm,  # type: ignore[arg-type]
        task_repository=FakeTaskRepo(),  # type: ignore[arg-type]
        report_repository=FakeReportRepo(),  # type: ignore[arg-type]
        settings=Settings(_env_file=None, llm_provider="mock"),
    )
    result = await service.answer("t1", "这个结论依赖什么？", [])
    assert "实验" in result["answer"]
    assert result["citations"][0]["evidence_id"] == "11111111-1111-1111-1111-111111111111"
    assert "研报正文" in llm.messages[-1].content


@pytest.mark.asyncio
async def test_chat_rejects_unfinished_report():
    service = ReportChatService(
        llm=FakeLLM(),  # type: ignore[arg-type]
        task_repository=FakeTaskRepo("PARSING"),  # type: ignore[arg-type]
        report_repository=FakeReportRepo(),  # type: ignore[arg-type]
        settings=Settings(_env_file=None, llm_provider="mock"),
    )
    with pytest.raises(ChatError) as exc:
        await service.answer("t1", "这个结论依赖什么？")
    assert exc.value.code == "REPORT_NOT_READY"
