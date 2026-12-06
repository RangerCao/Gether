"""主动反证检索：为已生成的 claim 在「其他视频」里寻找反驳证据。

背景
----
``detect_conflicts`` 比较的是**已经写进研报的 claims**。但 Writer 每章只看到
「按章节标题检索到的同立场 top-k 证据」，因此两条「主题相同、立场相反」的
claim 几乎不会同时出现，跨来源冲突长期为 0。

本模块把冲突发现从「被动等两条 claim 撞上」改成「主动为每条 claim 找反证」：

1. 用 claim 文本构造中性化 query，去索引里召回同主题候选；
2. 用**确定性规则**（数字不一致 / 否定极性相反 / 立场反义 / 限定词差异）
   判断候选证据是否构成反驳，不引入 LLM 判断；
3. 命中的真实证据被构造成「反方 claim」（带真实 ``evidence_id``），并产出
   一条标准 conflict，交由 ``apply_conflicts`` 生成 ``rebut`` / ``mixed`` 账本。

设计约束（与 docs/竞品分析.md、项目初衷与评测原则.md 的边界一致）：

- 全部判定确定性、可复现，绝不由 LLM 互相说服定真假；
- 反方 claim 的文本来自原片证据，忠于原片、可溯源、带时间戳；
- 只比较跨视频证据，单视频任务不参与（单视频不存在跨来源冲突）；
- 每个 claim 默认只取 1 条最强反证，避免刷屏与误报扩散；
- 检索/超时异常由调用方降级，本模块本身无 IO、可离线单测。
"""

from __future__ import annotations

from difflib import SequenceMatcher

from app.graph.guard import (
    NEGATIONS,
    NUMBER_RE,
    _normalize,
    extract_qualifiers,
    qualifier_diff,
)

#: 立场反义词对：一方命中 A 组、另一方命中 B 组即视为立场对立。
#: 显式词表是故意的——可审计、可复现，符合「确定性规则 + 证据账本」的定位。
POSITIVE_STANCE: tuple[str, ...] = (
    "提升", "提高", "增长", "增加", "上涨", "利好", "有效", "可行",
    "成功", "乐观", "准确", "支持", "安全", "推荐", "优势", "改善",
)
NEGATIVE_STANCE: tuple[str, ...] = (
    "下降", "降低", "减少", "下滑", "风险", "无效", "不可行", "失败",
    "谨慎", "夸大", "质疑", "隐患", "高估", "不推荐", "劣势", "恶化",
    "局限", "问题", "存疑", "争议",
)

#: 反证检索 query 的补充词：提示「同主题但结论不同」，主要召回靠主题向量。
COUNTER_QUERY_HINTS = "不同观点 相反结论 争议 风险 反例"

#: 绝对相似度下限，与可调阈值解耦。低于此值无论命中什么信号都判为
#: 「主题不相干」，避免把另一视频里随便一句带「风险」的话当反证。
#: 固定值而非 threshold 的倍数，是为了让 similarity_threshold 真正可控。
MIN_RELATION_SIMILARITY = 0.28


def build_counter_query(claim_text: str) -> str:
    """构造反证检索 query。

    去掉 claim 里已有的否定词，避免检索被原立场锚定（否则「不会增长」会把
    向量拉回原句本身）；再补少量反方提示词。主题词仍来自 claim 原文。
    """
    text = (claim_text or "").strip()
    for token in NEGATIONS:
        text = text.replace(token, "")
    text = " ".join(text.split())
    return f"{text} {COUNTER_QUERY_HINTS}".strip()


def _stance_opposition(left: str, right: str) -> bool:
    left_pos = any(word in left for word in POSITIVE_STANCE)
    left_neg = any(word in left for word in NEGATIVE_STANCE)
    right_pos = any(word in right for word in POSITIVE_STANCE)
    right_neg = any(word in right for word in NEGATIVE_STANCE)
    return (left_pos and right_neg) or (left_neg and right_pos)


def classify_counter_relation(
    claim_text: str,
    evidence_text: str,
    *,
    similarity_threshold: float = 0.42,
) -> dict | None:
    """确定性判定一条候选证据是否构成对 claim 的反驳。

    返回 ``{"type", "similarity", "rationale"}``；无明确对立信号返回 None。
    判定优先级：数字不一致 > 否定极性相反 > 立场反义 > 限定词差异。

    主题相关性是硬门槛（除非数字/立场命中，这两类信号本身已足够强，可放宽），
    用来压制「把无关的负面句子当成反驳」这类误报。
    """
    left = (claim_text or "").strip()
    right = (evidence_text or "").strip()
    if not left or not right:
        return None

    similarity = SequenceMatcher(
        None, _normalize(left), _normalize(right)
    ).ratio()

    left_numbers = set(NUMBER_RE.findall(left))
    right_numbers = set(NUMBER_RE.findall(right))
    numeric = bool(left_numbers and right_numbers and left_numbers != right_numbers)

    left_neg = any(token in left for token in NEGATIONS)
    right_neg = any(token in right for token in NEGATIONS)
    polarity = left_neg != right_neg

    stance = _stance_opposition(left, right)
    qdiff = qualifier_diff(
        {"qualifiers": extract_qualifiers(left)},
        {"qualifiers": extract_qualifiers(right)},
    )

    if not (numeric or polarity or stance or qdiff):
        return None
    strong = numeric or stance
    # 绝对下限：主题完全不相干一律不算反驳，且不受阈值放大影响。
    if similarity < MIN_RELATION_SIMILARITY:
        return None
    # 数字/立场命中时允许更低的字面相似度（正反表述用词本就不同），
    # 因为信号本身已足够强；仅靠否定或限定词差异时必须达到可调阈值。
    if not strong and similarity < similarity_threshold:
        return None

    # 判定优先级：限定词差异 > 数字不一致 > 否定极性 > 立场反义。
    # 限定词优先很关键：「2026 年提升 15%」与「2027 年提升 15%」并不是
    # 数字矛盾，而是适用范围不同，应归为 time_diff（mixed）而非
    # numeric_mismatch（rebut），否则会把「两句可能都对」误报成硬反驳。
    #
    # 冲突类型复用 ledger_entries.conflict_type 既有的 CHECK 白名单
    # （direct_contradiction / numeric_mismatch / condition_diff / time_diff），
    # 避免为一个新枚举值去改数据库约束、给已运行的 demo 库制造迁移风险。
    # 立场反义在语义上就是「直接矛盾」，具体触发规则保留在 rationale 里。
    if qdiff:
        ctype = qdiff
        rationale = f"限定词差异（{ctype}）"
    elif numeric:
        ctype = "numeric_mismatch"
        rationale = (
            f"数字不一致（{'/'.join(sorted(left_numbers))} ↔ "
            f"{'/'.join(sorted(right_numbers))}）"
        )
    elif polarity:
        ctype = "direct_contradiction"
        rationale = "否定极性相反"
    else:
        ctype = "direct_contradiction"
        rationale = "立场反义词命中"

    return {
        "type": ctype,
        "similarity": round(similarity, 3),
        "rationale": f"反证检索：{rationale}",
    }


def candidates_from_evidence_map(
    claims: list[dict],
    evidence_map: dict[str, dict],
    *,
    max_claims: int = 40,
    max_candidates_per_claim: int = 60,
) -> dict[str, list[dict]]:
    """把「其他视频」的证据组织成每个 claim 的反证候选集。

    纯内存、确定性、可离线复现：不依赖向量索引或网络，因此同一份基准集
    在任何机器上都会得到完全相同的裁决结果。候选预筛用词元重叠粗排，
    控制 O(claims × evidence) 规模，避免大任务在 adjudicate 节点卡住。
    """
    corpus = [
        (evidence_id, str(item.get("text") or "").strip())
        for evidence_id, item in evidence_map.items()
        if str(item.get("text") or "").strip()
    ]
    if not corpus:
        return {}
    result: dict[str, list[dict]] = {}
    for claim in claims[:max_claims]:
        bound_videos = {
            str(evidence_map[evidence_id].get("video_id"))
            for evidence_id in claim.get("evidence_ids", [])
            if evidence_id in evidence_map
        }
        bound_ids = set(claim.get("evidence_ids", []))
        claim_chars = set(_normalize(claim.get("text", "")))
        scored: list[tuple[int, str]] = []
        for evidence_id, text in corpus:
            if evidence_id in bound_ids:
                continue
            item = evidence_map[evidence_id]
            if str(item.get("video_id")) in bound_videos:
                continue
            overlap = len(claim_chars & set(_normalize(text)))
            scored.append((overlap, evidence_id))
        # 先按字符重叠粗排，取前 N 个再交给确定性规则精判。
        scored.sort(key=lambda pair: pair[0], reverse=True)
        result[claim["claim_id"]] = [
            {"evidence_id": evidence_id}
            for _, evidence_id in scored[:max_candidates_per_claim]
        ]
    return result


def build_counter_claims(
    claims: list[dict],
    candidates: dict[str, list[dict]],
    evidence_map: dict[str, dict],
    *,
    similarity_threshold: float = 0.42,
    max_per_claim: int = 1,
    max_evidence_reuse: int = 2,
) -> tuple[list[dict], list[dict]]:
    """把命中的反证构造成「反方 claim」与标准 conflict。

    Args:
        claims: 已生成的正文 claims。
        candidates: ``{claim_id: [{evidence_id, text?, video_id?}, ...]}``，
            由调用方检索得到；``text`` 可省略，权威文本取 ``evidence_map``。
        evidence_map: ``{evidence_id: {video_id, text, ...}}``。

    Returns:
        ``(counter_claims, counter_conflicts)``。两者结构与现有 claims /
        conflicts 完全一致，可直接并入 state 并交给 ``apply_conflicts``。
    """
    counter_claims: list[dict] = []
    conflicts: list[dict] = []
    evidence_use: dict[str, int] = {}

    for claim in claims:
        bound_ids = [
            evidence_id
            for evidence_id in claim.get("evidence_ids", [])
            if evidence_id in evidence_map
        ]
        if not bound_ids:
            # 无证据的 claim 谈不上「被其他来源反驳」，跳过。
            continue
        own_videos = {
            str(evidence_map[evidence_id].get("video_id"))
            for evidence_id in bound_ids
        }
        # 先收集全部命中，再按主题相关度挑最强的若干条，避免
        # 「第一条弱相关」占掉名额、把真正有力的反证挡在外面。
        matches: list[tuple[float, str, str, dict]] = []
        for candidate in candidates.get(claim["claim_id"], []):
            evidence_id = candidate.get("evidence_id")
            if not evidence_id or evidence_id not in evidence_map:
                continue
            if evidence_id in bound_ids:
                # 自己引用的证据不算反证。
                continue
            evidence = evidence_map[evidence_id]
            if str(evidence.get("video_id")) in own_videos:
                # 与现有 detect_conflicts 一致：同一视频内不构成跨来源冲突。
                continue
            text = str(evidence.get("text") or candidate.get("text") or "").strip()
            if not text:
                continue
            if evidence_use.get(evidence_id, 0) >= max_evidence_reuse:
                # 同一段反证最多支撑 N 组冲突，避免一处负面证据刷屏。
                continue
            relation = classify_counter_relation(
                claim.get("text", ""),
                text,
                similarity_threshold=similarity_threshold,
            )
            if relation is None:
                continue
            matches.append((relation["similarity"], evidence_id, text, relation))

        matches.sort(key=lambda item: item[0], reverse=True)
        for _, evidence_id, text, relation in matches[:max_per_claim]:
            evidence_use[evidence_id] = evidence_use.get(evidence_id, 0) + 1
            counter_claim = {
                "claim_id": _new_id(),
                "section_id": claim.get("section_id", ""),
                "text": text,
                "qualifiers": extract_qualifiers(text),
                "evidence_ids": [evidence_id],
                "support_score": 1.0,
                "verified": True,
                # 标记为检索产物：前端/评测可据此区分「正文结论」与「反方证据」。
                "origin": "counter_evidence",
                "counter_for": claim["claim_id"],
            }
            conflicts.append(
                {
                    "conflict_id": _new_id(),
                    "type": relation["type"],
                    "claim_ids": [claim["claim_id"], counter_claim["claim_id"]],
                    "evidence_ids": list(
                        dict.fromkeys([evidence_id, *bound_ids])
                    ),
                    "summary": (
                        f"{str(claim.get('text', ''))[:80]} ↔ "
                        f"反证：{text[:80]}"
                    ),
                    "similarity": relation["similarity"],
                    "rationale": relation["rationale"],
                    "origin": "counter_evidence",
                }
            )
            counter_claims.append(counter_claim)

    return counter_claims, conflicts


def _new_id() -> str:
    import uuid

    return str(uuid.uuid4())
