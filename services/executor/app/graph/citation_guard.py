"""引用忠实度前置 guard：句级证据绑定校验与「不可核验结论」降级。

背景
----
质量审计（eval/results/report_quality/）显示 `unsupported` claim 最高 40/83，
但逐条看文本后发现，拉低支持率的主因不是「编造结论」，而是三类**不该被
当成 claim 抽取**的文本：

1. Markdown 加粗小标题 / 章节标题（``**订阅与使用成本**``）；
2. Writer 在证据不足时的诚实元陈述（「现有证据不足，无法…」）；
3. 无引用的过渡句、概述句（「购买二手车对新手有几个实际好处。」）。

因此本模块做两件事，都是**确定性、可复现、不引入 LLM**：

- :func:`is_claim_candidate`：判定一句话是不是「可核验的事实断言」，
  把标题 / 元陈述 / 过短过渡句挡在 claim 抽取之外；
- :func:`screen_drafts`：对 drafts 逐句校验引用有效率与证据时间戳合法性。
  无引用的事实句**硬降级**（移出正文），有引用但字面相似度偏低/时间戳
  异常的**软降级**（正文保留、列入 gaps 供复核）——避免把合理转述删掉，
  重现「研报只剩标题」问题。

设计约束
--------
- 不删除「证据不足」这类诚实降级话术（那是正确行为，只是不该算作 claim）；
- 不因为一句缺引用就整章抹掉，保留可核验内容，缺口单独列出供 HITL 复核；
- 时间戳合法性按 evidence_map 的 ``start_ms`` / ``end_ms`` 确定性判断；
- 阈值全部走 Settings，可关、可调，失败降级不阻塞研报产出。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.graph.guard import CITATION_RE, SENTENCE_RE, _normalize

#: 纯标题：Markdown 标题、闭合加粗的名词短语、列表项。
#: 注意「**其一，高阶用法下存在…。」这种未闭合加粗引导句是**实质论断**，
#: 不是标题——它会因为无引用被 screen_drafts 降级进 gaps，不能在这里丢弃。
HEADING_RE = re.compile(r"^\s*(#{1,6}\s|[-*]\s+)")
CLOSED_BOLD_RE = re.compile(r"^\*\*(.+)\*\*\s*[。！？]?\s*$")
#: 行首/行尾的加粗标记，规范化后参与内容判断。
LEADING_BOLD_RE = re.compile(r"^\*\*")


def strip_bold_markers(text: str) -> str:
    """剥离行首/成对加粗标记，便于判断句子实质内容。"""
    cleaned = (text or "").strip()
    match = CLOSED_BOLD_RE.match(cleaned)
    if match:
        return match.group(1).strip()
    return LEADING_BOLD_RE.sub("", cleaned, count=1).strip()
#: Writer 在证据不足时的诚实降级话术（不是事实断言，不该计入 unsupported）。
INSUFFICIENT_RE = re.compile(
    r"(现有证据不足|证据不足|无法(进一步)?(展开|判断|形成|得出|给出)|"
    r"未提及|未给出|尚不清楚|不作(确定性)?判断|本章无法|难以(得出|判断)|"
    r"不足以(支持|形成|得出|给出)|没有(提供|给出).{0,12}(数据|结论|证据))"
)
#: 纯过渡/引导句（无实质信息量），也不该算作 claim。
TRANSITION_RE = re.compile(
    r"^(因此|所以|综上|总之|下面|以下|首先|其次|最后|另外|此外|"
    r"针对|关于|就|在|从|通过|结合)[^。！？]{0,12}[，,：:]?\s*$"
)


def is_claim_candidate(sentence: str) -> bool:
    """判断一句是否应当被抽取为 claim（纯文本形态判定）。

    注意：**不以「是否带引用」为门槛**。没有绑定证据的事实断言同样要抽成
    claim，才能由 ``build_ledger`` 生成 ``no_evidence`` 条目、由
    ``single_gaps`` 列进证据缺口；否则「证据缺口」能力会整体失效。
    这里只排除三类根本不是断言的文本：标题、诚实降级元陈述、过短过渡句。

    Returns:
        True 表示这是可核验的事实断言，应进入 claims / ledger。
    """
    text = (sentence or "").strip()
    if not text:
        return False
    if HEADING_RE.match(text):
        return False
    # 闭合加粗的纯名词短语是标题（「**订阅与使用成本**」），剥掉后
    # 仍是短片段，会被下面的长度规则挡掉；未闭合的加粗引导句保留为论断。
    normalized = strip_bold_markers(text)
    if INSUFFICIENT_RE.search(normalized):
        # 诚实降级话术保留在正文，但不作为 claim 计入支持率。
        return False
    if len(_normalize(normalized)) < 8:
        # 过短片段（如「其一」「实测」「订阅与使用成本」）不构成断言。
        return False
    return not TRANSITION_RE.match(normalized)


def collect_unbound_assertions(
    drafts: dict[str, str],
    *,
    max_items: int = 12,
) -> list[dict]:
    """从**原始** drafts 收集「无有效引用、但属于事实断言」的句子。

    ``enforce_citations`` 会把这些句子从正文删掉；若不在这里先收集，
    降级明细就丢失了，前端「证据缺口」永远为空。只读原始文本，不改 drafts，
    因此可以在 enforce_citations 之前或之后安全调用。
    """
    gaps: list[dict] = []
    for section_id, text in drafts.items():
        for paragraph in (text or "").split("\n"):
            for sentence in SENTENCE_RE.findall(paragraph):
                stripped = sentence.strip()
                if not stripped or CITATION_RE.search(stripped):
                    continue
                plain = CITATION_RE.sub("", stripped).strip()
                if not is_claim_candidate(plain):
                    continue  # 标题 / 元陈述 / 过渡句：本就不该有引用
                if len(gaps) >= max_items:
                    return gaps
                gaps.append(
                    {
                        "claim_id": f"gap-{section_id}-{len(gaps)}",
                        "section_id": section_id,
                        "text": plain,
                        "reason": "结论未绑定可核验的原片证据，已从正文移除",
                    }
                )
    return gaps


def _evidence_time_valid(evidence: dict) -> bool:
    """证据时间轴合法性：非负且 end > start；缺字段视为未知（放行）。"""
    start = evidence.get("start_ms")
    end = evidence.get("end_ms")
    if start is None or end is None:
        return True
    try:
        return float(start) >= 0 and float(end) > float(start)
    except (TypeError, ValueError):
        return False


@dataclass
class GuardReport:
    """前置 guard 的统计与降级明细。"""

    sentences_total: int = 0
    sentences_kept: int = 0
    #: 硬降级：无引用的事实句，已从正文移除。
    sentences_downgraded: int = 0
    #: 软降级：保留在正文、但列入证据缺口供复核。
    sentences_flagged: int = 0
    claims_skipped_non_assertion: int = 0
    citations_invalid_time: int = 0
    gaps: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "sentences_total": self.sentences_total,
            "sentences_kept": self.sentences_kept,
            "sentences_downgraded": self.sentences_downgraded,
            "sentences_flagged": self.sentences_flagged,
            "claims_skipped_non_assertion": self.claims_skipped_non_assertion,
            "citations_invalid_time": self.citations_invalid_time,
            "gaps": len(self.gaps),
        }


def screen_drafts(
    drafts: dict[str, str],
    evidence_map: dict[str, dict],
    *,
    enabled: bool = True,
    min_support: float = 0.20,
    max_gaps: int = 12,
) -> tuple[dict[str, str], GuardReport]:
    """逐句校验引用绑定，把不忠实句从正文降级进 gaps。

    逐句处理，保留段落结构；只动「事实断言但证据不支撑」的句子，
    标题与诚实降级话术原样保留（避免用户上次反馈的「只剩标题」问题）。

    Args:
        drafts: ``{section_id: markdown}``，应已过 ``enforce_citations``。
        evidence_map: ``{evidence_id: {text, start_ms, end_ms, ...}}``。
        enabled: 关闭时原样返回（用于 A/B 与紧急降级）。
        min_support: claim 与证据文本的最低相似度，低于则视为不支撑。
        max_gaps: 最多降级多少条，防止大段正文被搬空。

    Returns:
        ``(screened_drafts, report)``
    """
    report = GuardReport()
    if not enabled:
        return dict(drafts), report

    from difflib import SequenceMatcher

    valid_ids = set(evidence_map)
    screened: dict[str, str] = {}

    for section_id, text in drafts.items():
        output_paragraphs: list[str] = []
        for paragraph in (text or "").split("\n"):
            sentences = SENTENCE_RE.findall(paragraph)
            if not sentences:
                continue
            kept: list[str] = []
            for sentence in sentences:
                stripped = sentence.strip()
                if not stripped:
                    continue
                report.sentences_total += 1
                ids = [
                    item for item in CITATION_RE.findall(stripped)
                    if item in valid_ids
                ]
                plain = CITATION_RE.sub("", stripped).strip()

                # 与 claims_from_drafts 共用同一套判定，避免两处规则漂移：
                # 标题 / 元陈述 / 过短过渡句不是断言，正文保留但不计 claim，
                # 也绝不因为「没有引用」就被降级（否则研报会被删成只剩骨架）。
                if not is_claim_candidate(plain):
                    report.claims_skipped_non_assertion += 1
                    kept.append(sentence)
                    report.sentences_kept += 1
                    continue

                if not ids:
                    # 没有有效引用的事实句：不写进正文（enforce_citations 已删，
                    # 这里是二次兜底），记入 gaps 供人工复核。
                    if len(report.gaps) < max_gaps and len(_normalize(plain)) >= 8:
                        report.gaps.append(
                            {
                                # 前端 gap-card 以 claim_id 作为 React key，
                                # 且 api.ts 的 gaps 契约要求该字段必填。
                                "claim_id": f"gap-{section_id}-{report.sentences_downgraded}",
                                "section_id": section_id,
                                "text": plain,
                                "reason": "结论未绑定可核验的原片证据",
                            }
                        )
                    report.sentences_downgraded += 1
                    continue

                # 校验引用证据的时间戳合法性与文本支撑度。
                invalid_time = [
                    evidence_id for evidence_id in ids
                    if not _evidence_time_valid(evidence_map[evidence_id])
                ]
                if invalid_time:
                    report.citations_invalid_time += len(invalid_time)
                usable_ids = [i for i in ids if i not in invalid_time]
                best_score = max(
                    (
                        SequenceMatcher(
                            None,
                            _normalize(plain),
                            _normalize(str(evidence_map[i].get("text") or "")),
                        ).ratio()
                        for i in usable_ids
                    ),
                    default=0.0,
                )
                if best_score < min_support or invalid_time:
                    # 软降级：句子仍带合法引用、只是字面相似度偏低或时间戳异常，
                    # 正文保留（避免把合理转述删掉，重现「研报只剩标题」问题），
                    # 但列入证据缺口供人工复核，并在账本中标为未验证。
                    if len(report.gaps) < max_gaps:
                        report.gaps.append(
                            {
                                "claim_id": f"gap-{section_id}-{report.sentences_downgraded}",
                                "section_id": section_id,
                                "text": plain,
                                "reason": (
                                    "引用时间戳无效，已从证据支撑中排除"
                                    if invalid_time
                                    else "引用存在但与原片措辞差异较大（疑似转述），建议回看"
                                ),
                            }
                        )
                    report.sentences_flagged += 1

                kept.append(sentence)
                report.sentences_kept += 1
            if kept:
                output_paragraphs.append("".join(kept).strip())
        screened[section_id] = "\n".join(output_paragraphs).strip()

    return screened, report
