"""研报追问：只基于已生成研报和原片证据回答。"""

from __future__ import annotations

from typing import Any

from app.core.config import Settings
from app.graph.guard import CITATION_RE
from app.graph.repository import ReportRepository
from app.llm.base import LLMClient, LLMRole, Message
from app.repository import TaskRepository

CHAT_SYSTEM = """你是 Gether 研报追问助手。用户已经拿到一份视频研报，现在针对研报内容追问。
硬性要求：
1. 只依据下面提供的研报正文、claims 和 citations 回答，不得引入研报之外的知识或凭空补充；
2. 研报没有足够信息时，明确回答“研报中没有足够证据回答这个问题”，并指出缺少什么；
3. 如果回答涉及事实或原片内容，尽量在句末使用 [ev:<evidence_id>] 引用证据；
4. 不要复述整篇研报，直接回答用户问题；可以分点，但要简洁；
   不要在文末单独列出参考文献、链接或时间戳清单；引用直接写在对应事实句后；
5. 不要把作者的主张写成客观事实；必要时说明“研报将其归为作者观点”；
6. 用中文回答。"""


class ChatError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ReportChatService:
    def __init__(
        self,
        *,
        llm: LLMClient,
        task_repository: TaskRepository,
        report_repository: ReportRepository,
        settings: Settings,
    ) -> None:
        self.llm = llm
        self.task_repository = task_repository
        self.report_repository = report_repository
        self.settings = settings

    async def answer(
        self,
        task_id: str,
        message: str,
        history: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        message = message.strip()
        if not message:
            raise ChatError("EMPTY_MESSAGE", "问题不能为空")
        task = await self.task_repository.get_task(task_id)
        if task is None:
            raise ChatError("TASK_NOT_FOUND", "任务不存在")
        if task.get("status") != "DONE":
            raise ChatError("REPORT_NOT_READY", "研报尚未完成，暂时不能追问")
        report = await self.report_repository.get_report(task_id)
        if not report.get("sections"):
            raise ChatError("REPORT_EMPTY", "研报正文为空，无法回答追问")

        context = self._build_context(task, report)
        conversation = self._history(history)
        user_content = (
            "<report>\n"
            + context
            + "\n</report>\n\n"
            + "<conversation>\n"
            + conversation
            + "\n</conversation>\n\n"
            + f"<question>{message}</question>"
        )
        raw = await self.llm.complete(
            LLMRole.WRITER,
            [Message("system", CHAT_SYSTEM), Message("user", user_content)],
            max_tokens=min(max(self.settings.llm_max_tokens, 1200), 2400),
        )
        answer = raw.strip()
        citations = self._citations_for(answer, report.get("citations") or [])
        return {
            "task_id": task_id,
            "answer": answer,
            "citations": citations,
        }

    def _build_context(self, task: dict[str, Any], report: dict[str, Any]) -> str:
        input_json = task.get("input_json") or {}
        question = str(input_json.get("question") or "").strip()
        kind = str(input_json.get("kind") or "multi_video")
        video = input_json.get("video_meta") or {}
        lines: list[str] = [
            f"任务类型：{kind}",
            f"用户最初的问题：{question or '（未提供）'}",
        ]
        if video.get("title"):
            lines.append(f"视频标题：{video['title']}")
        if video.get("uploader"):
            lines.append(f"UP主：{video['uploader']}")

        sections = report.get("sections") or []
        section_text: list[str] = []
        for section in sections:
            title = str(section.get("title") or "")
            content = str(section.get("content_md") or "").strip()
            if content:
                section_text.append(f"## {title}\n{content}")
        joined = "\n\n".join(section_text)
        # 研报通常远小于上下文窗口；异常长报告保留前 24000 字。
        lines.append("\n研报正文：\n" + joined[:24000])
        if len(joined) > 24000:
            lines.append("\n（研报正文过长，以上为节选）")

        claims = report.get("claims") or []
        claim_lines = []
        for claim in claims[:60]:
            evidence_ids = ", ".join(
                str(item) for item in claim.get("evidence_ids") or []
            )
            suffix = f" [{evidence_ids}]" if evidence_ids else ""
            claim_lines.append(f"- {claim.get('text', '')}{suffix}")
        if claim_lines:
            lines.append("\nclaims：\n" + "\n".join(claim_lines))

        citations = report.get("citations") or []
        citation_lines = []
        for citation in citations[:60]:
            citation_lines.append(
                f"- [ev:{citation.get('evidence_id')}] "
                f"{citation.get('source_video_id')} "
                f"{_clock(citation.get('start_ms', 0))}-"
                f"{_clock(citation.get('end_ms', 0))}: "
                f"{str(citation.get('quote') or '')[:320]}"
            )
        if citation_lines:
            lines.append("\n可引用证据：\n" + "\n".join(citation_lines))
        return "\n".join(lines)

    @staticmethod
    def _history(history: list[dict[str, str]] | None) -> str:
        if not history:
            return "（无历史对话）"
        turns = []
        for turn in history[-8:]:
            role = str(turn.get("role") or "user")
            content = str(turn.get("content") or "").strip()
            if not content:
                continue
            if role not in {"user", "assistant"}:
                role = "user"
            turns.append(f"{role}: {content[:1200]}")
        return "\n".join(turns) or "（无历史对话）"

    @staticmethod
    def _citations_for(answer: str, citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_id = {str(item.get("evidence_id")): item for item in citations}
        ids = list(dict.fromkeys(CITATION_RE.findall(answer)))
        return [by_id[evidence_id] for evidence_id in ids if evidence_id in by_id]


def _clock(ms: Any) -> str:
    total = max(int(ms or 0), 0) // 1000
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"
