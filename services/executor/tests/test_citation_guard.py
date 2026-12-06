"""引用忠实度前置 guard：claim 抽取过滤与句级降级。"""

from __future__ import annotations

from app.graph.citation_guard import (
    GuardReport,
    collect_unbound_assertions,
    is_claim_candidate,
    screen_drafts,
)
from app.graph.guard import build_ledger, claims_from_drafts

E1 = "11111111-1111-1111-1111-111111111111"
E2 = "22222222-2222-2222-2222-222222222222"


def _evidence_map() -> dict:
    return {
        E1: {"video_id": "v1", "text": "实测该方案能提升产能 15%", "start_ms": 1000, "end_ms": 5000},
        E2: {"video_id": "v2", "text": "另一路实测认为产能提升仅 5%", "start_ms": 6000, "end_ms": 9000},
    }


# ---------- is_claim_candidate ----------

def test_headings_are_not_claims():
    assert not is_claim_candidate("**订阅与使用成本**")
    assert not is_claim_candidate("## 核心结论")
    assert not is_claim_candidate("- 成本与风险")


def test_unclosed_bold_lead_is_a_real_assertion():
    # 未闭合加粗引导句是实质论断，应抽成 claim → 无引用 → 由 screen_drafts
    # 降级进 gaps，而不是被当成标题静默丢弃。
    assert is_claim_candidate("**其一，高阶用法下存在全流程自动化的空间。")
    assert is_claim_candidate("**贬值问题并未因二手身份而消失。")


def test_insufficient_evidence_meta_statements_are_not_claims():
    samples = [
        "现有证据不足以给出确定性结论。",
        "这些证据只反映具体操作流程，本章无法就效率提升与否作出确定性判断。",
        "关于防水等级，现有证据均未提及，无法进一步判断。",
    ]
    for text in samples:
        assert not is_claim_candidate(text), text


def test_unbound_factual_assertion_is_still_a_claim():
    # 无引用的事实断言必须保留：它是「证据缺口」的来源。
    assert is_claim_candidate("该方案在实际产线上会带来明显的维护成本上升。")


def test_short_fragments_and_transitions_are_not_claims():
    assert not is_claim_candidate("实测")
    assert not is_claim_candidate("其一")
    assert not is_claim_candidate("综上，")


def test_real_assertions_are_claims():
    assert is_claim_candidate("实测该方案能提升产能 15%")
    assert is_claim_candidate("该行业增速将达到 10%")


# ---------- 审计样本回归 ----------

def test_audit_sample_unsupported_texts_are_filtered():
    """直接取自 eval/results/report_quality 的真实 unsupported 文本。"""
    drafts = {
        "s1": (
            "**订阅与使用成本**" + chr(10)
            + f"实测该方案能提升产能 15% [ev:{E1}]。" + chr(10)
            + "**证据不足之处**" + chr(10)
            + "关于防水等级与接缝压胶工艺，现有证据均未提及，无法进一步判断。"
        )
    }
    claims, _ = claims_from_drafts(drafts, _evidence_map())
    assert len(claims) == 1
    assert "产能" in claims[0]["text"]
    ledger = build_ledger(claims, _evidence_map())
    assert all(entry["support_relation"] != "no_evidence" for entry in ledger)


# ---------- screen_drafts ----------

def test_screen_drafts_keeps_supported_and_downgrades_unbound():
    drafts = {
        "s1": (
            f"实测该方案能提升产能 15% [ev:{E1}]。" + chr(10)
            + "该方案还会显著降低长期运维成本。"  # 无引用事实句
        )
    }
    screened, report = screen_drafts(drafts, _evidence_map())
    assert "产能 15%" in screened["s1"]
    assert "降低长期运维成本" not in screened["s1"]
    assert report.sentences_downgraded >= 1
    assert any("未绑定" in gap["reason"] for gap in report.gaps)


def test_screen_drafts_flags_low_support_citation_without_deleting():
    # 软降级：句子带合法引用，正文必须保留（保护完整性），但列入 gaps。
    drafts = {"s1": f"一个与原片完全无关的论述 [ev:{E1}]。"}
    screened, report = screen_drafts(drafts, _evidence_map(), min_support=0.5)
    assert "完全无关" in screened["s1"]
    assert report.sentences_downgraded == 0
    assert report.sentences_flagged == 1
    assert any("疑似转述" in gap["reason"] for gap in report.gaps)


def test_screen_drafts_rejects_invalid_timestamp():
    evidence_map = _evidence_map()
    evidence_map[E1]["end_ms"] = 500  # end < start
    drafts = {"s1": f"实测该方案能提升产能 15% [ev:{E1}]。"}
    _, report = screen_drafts(drafts, evidence_map)
    assert report.citations_invalid_time >= 1


def test_screen_drafts_preserves_headings_and_meta_statements():
    # 不能因为 guard 把研报删成只剩骨架（用户上次反馈过「完整性不足」）。
    drafts = {
        "s1": (
            "**核心结论**" + chr(10)
            + f"实测该方案能提升产能 15% [ev:{E1}]。" + chr(10)
            + "关于长期耐久性，现有证据不足，无法进一步展开。"
        )
    }
    screened, _ = screen_drafts(drafts, _evidence_map())
    assert "**核心结论**" in screened["s1"]
    assert "证据不足" in screened["s1"]


def test_screen_drafts_disabled_is_noop():
    drafts = {"s1": "没有任何引用的事实句。"}
    screened, report = screen_drafts(drafts, _evidence_map(), enabled=False)
    assert screened == drafts
    assert report.sentences_total == 0


def test_screen_drafts_gaps_are_capped():
    lines = [f"第 {i} 条没有绑定任何证据的事实断言。" for i in range(30)]
    drafts = {"s1": chr(10).join(lines)}
    _, report = screen_drafts(drafts, _evidence_map(), max_gaps=3)
    assert len(report.gaps) == 3
    assert report.sentences_downgraded == 30


def test_collect_unbound_assertions_from_raw_drafts():
    """硬降级明细必须从原始 drafts 收集（enforce_citations 会先删句）。"""
    drafts = {
        "s1": (
            f"实测该方案能提升产能 15% [ev:{E1}]。" + chr(10)
            + "**订阅与使用成本**" + chr(10)
            + "该方案还会显著降低企业的长期运维开支。" + chr(10)
            + "关于长期耐久性，现有证据不足，无法进一步展开。"
        )
    }
    gaps = collect_unbound_assertions(drafts)
    assert len(gaps) == 1
    assert "运维开支" in gaps[0]["text"]
    assert "已从正文移除" in gaps[0]["reason"]
    assert gaps[0]["claim_id"].startswith("gap-s1-")
    # 标题 / 元陈述 / 有引用句都不该进 gaps
    assert not any("订阅与使用成本" in g["text"] for g in gaps)
    assert not any("证据不足" in g["text"] for g in gaps)


def test_guard_report_as_dict():
    report = GuardReport(
        sentences_total=3, sentences_kept=2, sentences_downgraded=1,
        claims_skipped_non_assertion=1, citations_invalid_time=0,
        gaps=[{"text": "x", "reason": "y", "section_id": "s1"}],
    )
    d = report.as_dict()
    assert d["gaps"] == 1
    assert d["sentences_kept"] == 2
