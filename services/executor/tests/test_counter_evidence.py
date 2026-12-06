"""主动反证检索：确定性判定、候选构造、账本兑现与降级。"""

from __future__ import annotations

from app.graph.counter_evidence import (
    build_counter_claims,
    build_counter_query,
    candidates_from_evidence_map,
    classify_counter_relation,
)
from app.graph.guard import apply_conflicts, build_ledger, detect_conflicts

V1 = "v1"
V2 = "v2"

E_SUPPORT = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
E_REBUT = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
E_OTHER = "cccccccc-cccc-cccc-cccc-cccccccccccc"


def _claim(claim_id: str, text: str, evidence_ids: list[str]) -> dict:
    return {
        "claim_id": claim_id,
        "section_id": "s1",
        "text": text,
        "qualifiers": {},
        "evidence_ids": evidence_ids,
        "support_score": 0.9,
        "verified": True,
    }


def _evidence_map() -> dict:
    return {
        E_SUPPORT: {"video_id": V1, "text": "该行业增速将达到 10%", "modality": "asr"},
        E_REBUT: {"video_id": V2, "text": "该行业增速将下降到 3%", "modality": "asr"},
        E_OTHER: {"video_id": V2, "text": "该工具存在明显的质量风险", "modality": "asr"},
    }


# ---------- classify_counter_relation ----------

def test_numeric_mismatch_is_detected():
    rel = classify_counter_relation("该行业增速将达到 10%", "该行业增速将下降到 3%")
    assert rel is not None
    assert rel["type"] == "numeric_mismatch"
    assert rel["similarity"] > 0.4


def test_negation_polarity_is_direct_contradiction():
    rel = classify_counter_relation("AI 编程工具能提升效率", "AI 编程工具不会提升效率")
    assert rel is not None
    assert rel["type"] == "direct_contradiction"


def test_stance_opposition_maps_to_whitelisted_type():
    # 立场反义不能引入新的 conflict_type（ledger_entries 有 CHECK 白名单）。
    rel = classify_counter_relation("AI 编程工具能提升效率", "AI 编程工具反而降低效率")
    assert rel is not None
    assert rel["type"] in {
        "direct_contradiction", "numeric_mismatch", "time_diff", "condition_diff"
    }
    assert "立场" in rel["rationale"] or "否定" in rel["rationale"]


def test_unrelated_negative_sentence_is_not_a_rebuttal():
    # 另一视频里随便一句带「风险」的话，主题不相干，不能算反证。
    rel = classify_counter_relation("该行业增速将达到 10%", "咖啡机存在漏电风险")
    assert rel is None


def test_same_stance_sentence_is_not_a_rebuttal():
    rel = classify_counter_relation("该行业增速将达到 10%", "该行业增速确实将达到 10%")
    assert rel is None


def test_similarity_threshold_governs_weak_signals():
    # 仅命中「否定极性」的弱信号：默认阈值可检出，调高阈值后应被拒绝。
    text_a, text_b = "AI 编程工具能提升效率", "AI 编程工具不会提升效率"
    assert classify_counter_relation(text_a, text_b) is not None
    assert classify_counter_relation(text_a, text_b, similarity_threshold=0.99) is None


def test_strong_signals_are_not_bounded_by_tunable_threshold():
    # 数字/立场反义是强信号：正反表述天然字面差异大，只受固定绝对下限约束，
    # 不应被调高的 similarity_threshold 误杀。
    text_a, text_b = "该行业增速将达到 10%", "该行业增速将下降到 3%"
    assert classify_counter_relation(text_a, text_b) is not None
    assert classify_counter_relation(text_a, text_b, similarity_threshold=0.99) is not None


def test_build_counter_query_strips_negation_and_adds_hints():
    query = build_counter_query("AI 编程工具不会提升效率")
    assert "不会" not in query
    assert "争议" in query


# ---------- candidates_from_evidence_map ----------

def test_candidates_exclude_same_video_and_bound_evidence():
    claims = [_claim("c1", "该行业增速将达到 10%", [E_SUPPORT])]
    candidates = candidates_from_evidence_map(claims, _evidence_map())
    ids = {item["evidence_id"] for item in candidates["c1"]}
    assert E_SUPPORT not in ids  # 自己引用的证据
    assert E_REBUT in ids and E_OTHER in ids  # 其他视频的未引用证据


def test_candidates_cap_claims_and_candidates():
    claims = [_claim(f"c{i}", "该行业增速将达到 10%", [E_SUPPORT]) for i in range(10)]
    candidates = candidates_from_evidence_map(
        claims, _evidence_map(), max_claims=3, max_candidates_per_claim=1
    )
    assert len(candidates) == 3
    assert all(len(items) <= 1 for items in candidates.values())


# ---------- build_counter_claims ----------

def test_counter_claims_produce_conflicts_and_rebut_ledger():
    """核心兑现：观点相反的两条视频证据 → conflicts>0 且账本出现 rebut/mixed。"""
    claims = [_claim("c1", "该行业增速将达到 10%", [E_SUPPORT])]
    evidence_map = _evidence_map()
    candidates = candidates_from_evidence_map(claims, evidence_map)
    counter_claims, conflicts = build_counter_claims(claims, candidates, evidence_map)

    assert len(conflicts) >= 1
    assert conflicts[0]["type"] in {
        "numeric_mismatch", "direct_contradiction", "time_diff", "condition_diff"
    }
    assert conflicts[0]["claim_ids"][0] == "c1"
    assert E_REBUT in conflicts[0]["evidence_ids"]
    assert counter_claims[0]["origin"] == "counter_evidence"
    assert counter_claims[0]["counter_for"] == "c1"

    all_claims = [*claims, *counter_claims]
    ledger = build_ledger(all_claims, evidence_map)
    ledger = apply_conflicts(ledger, conflicts, all_claims)
    relations = {entry["support_relation"] for entry in ledger}
    assert "rebut" in relations or "mixed" in relations
    assert all(
        entry["conflict_type"] in {
            "direct_contradiction", "numeric_mismatch",
            "condition_diff", "time_diff", "none",
        }
        for entry in ledger
    )


def test_counter_claims_pick_most_relevant_rebuttal():
    # 有两条候选反证：数值相反（更相关）与泛泛的「风险」（较弱），
    # 应优先选主题更接近的数值反证。
    claims = [_claim("c1", "该行业增速将达到 10%", [E_SUPPORT])]
    evidence_map = _evidence_map()
    candidates = {"c1": [
        {"evidence_id": E_OTHER}, {"evidence_id": E_REBUT},
    ]}
    _, conflicts = build_counter_claims(claims, candidates, evidence_map, max_per_claim=1)
    assert len(conflicts) == 1
    assert E_REBUT in conflicts[0]["evidence_ids"]


def test_same_video_evidence_never_produces_conflict():
    claim = _claim("c1", "该行业增速将达到 10%", [E_SUPPORT])
    evidence_map = {
        E_SUPPORT: {"video_id": V1, "text": "该行业增速将达到 10%"},
        E_REBUT: {"video_id": V1, "text": "该行业增速将下降到 3%"},  # 同一视频
    }
    candidates = {"c1": [{"evidence_id": E_REBUT}]}
    counter_claims, conflicts = build_counter_claims([claim], candidates, evidence_map)
    assert counter_claims == [] and conflicts == []


def test_no_candidates_is_safe_noop():
    claims = [_claim("c1", "该行业增速将达到 10%", [E_SUPPORT])]
    assert build_counter_claims(claims, {}, _evidence_map()) == ([], [])


def test_bound_evidence_is_never_a_rebuttal():
    claim = _claim("c1", "该行业增速将达到 10%", [E_SUPPORT, E_REBUT])
    evidence_map = _evidence_map()
    candidates = {"c1": [{"evidence_id": E_REBUT}]}  # 已引用
    assert build_counter_claims([claim], candidates, evidence_map) == ([], [])


def test_evidence_reuse_is_capped():
    evidence_map = _evidence_map()
    claims = [
        _claim("c1", "该行业增速将达到 10%", [E_SUPPORT]),
        _claim("c2", "该行业增速将达到 10%", [E_SUPPORT]),
        _claim("c3", "该行业增速将达到 10%", [E_SUPPORT]),
    ]
    candidates = {
        claim["claim_id"]: [{"evidence_id": E_REBUT}] for claim in claims
    }
    _, conflicts = build_counter_claims(
        claims, candidates, evidence_map, max_evidence_reuse=1
    )
    assert len(conflicts) == 1


# ---------- 与既有冲突检测并存 ----------

def test_counter_conflicts_coexist_with_claim_level_conflicts():
    # 正文里已有一对数字冲突 claim；反证检索仍能针对其余 claim 追加冲突。
    claims = [
        _claim("c1", "该行业增速将达到 10%", [E_SUPPORT]),
        _claim("c2", "该行业增速将下降到 3%", [E_REBUT]),
    ]
    evidence_map = _evidence_map()
    claim_level = detect_conflicts(claims, evidence_map)
    candidates = candidates_from_evidence_map(claims, evidence_map)
    _, counter = build_counter_claims(claims, candidates, evidence_map)
    assert len(claim_level) >= 1  # 原有能力不受影响
    assert isinstance(counter, list)  # 新能力可叠加
