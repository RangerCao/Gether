"""离线冲突裁决评测：验证主动反证检索能否把 conflicts 从 0 变成有。

不依赖运行中的服务、LLM、向量索引或网络，只调用 app.graph.counter_evidence
的确定性纯函数，因此结果完全可复现、可直接进 CI 门禁。

用法：
    python eval/scripts/eval_conflicts.py
    python eval/scripts/eval_conflicts.py --min-precision 0.8 --min-recall 0.8
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "executor"))

from app.graph.counter_evidence import (  # noqa: E402
    build_counter_claims,
    candidates_from_evidence_map,
)
from app.graph.guard import (  # noqa: E402
    apply_conflicts,
    build_ledger,
)

DATASET = ROOT / "eval/datasets/conflict_pairs.json"
OUT = ROOT / "eval/results/conflicts"


def _materialize(case: dict) -> tuple[list[dict], dict[str, dict], list[dict]]:
    """把标注 case 转成 claims / evidence_map / 基线 conflicts。"""
    support_id = "e0000000-0000-0000-0000-000000000000"
    evidence_map: dict[str, dict] = {
        support_id: {
            "video_id": case["support"]["video_id"],
            "text": case["support"]["text"],
            "modality": "asr",
        }
    }
    for index, item in enumerate(case["corpus"], start=1):
        evidence_map[f"e{index:08d}-0000-0000-0000-000000000000"] = {
            "video_id": item["video_id"],
            "text": item["text"],
            "modality": "asr",
        }
    claims = [
        {
            "claim_id": "c0000000-0000-0000-0000-000000000000",
            "section_id": "s1",
            "text": case["claim_text"],
            "qualifiers": {},
            "evidence_ids": [support_id],
            "support_score": 1.0,
            "verified": True,
        }
    ]
    return claims, evidence_map, []


def evaluate(case: dict) -> dict:
    claims, evidence_map, _ = _materialize(case)
    candidates = candidates_from_evidence_map(claims, evidence_map)
    counter_claims, counter_conflicts = build_counter_claims(
        claims, candidates, evidence_map
    )
    detected = bool(counter_conflicts)

    all_claims = [*claims, *counter_claims]
    ledger = build_ledger(all_claims, evidence_map)
    ledger = apply_conflicts(ledger, counter_conflicts, all_claims)
    has_rebut = any(
        entry["support_relation"] in {"rebut", "mixed"} for entry in ledger
    )
    # 反方 claim 必须引用语料中真实存在、且来自其他视频的证据。
    rebut_evidence_valid = bool(counter_claims) and all(
        set(claim["evidence_ids"]) <= set(evidence_map)
        for claim in counter_claims
    )
    expected = bool(case["expect_conflict"])
    detected_type = counter_conflicts[0]["type"] if counter_conflicts else None
    expect_type = case.get("expect_type")
    # 正向 case 还要求冲突类型与标注一致，否则「类型乱判」也能混过门禁。
    type_correct = (
        not expected
        or not expect_type
        or detected_type == expect_type
    )
    return {
        "id": case["id"],
        "topic": case["topic"],
        "expected": expected,
        "detected": detected,
        "conflicts": len(counter_conflicts),
        "type": detected_type,
        "expect_type": expect_type,
        "type_correct": type_correct,
        "ledger_rebut_or_mixed": has_rebut,
        "rebut_evidence_valid": rebut_evidence_valid,
        "correct": detected == expected and type_correct,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-precision", type=float, default=0.75)
    parser.add_argument("--min-recall", type=float, default=0.75)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    data = json.loads(DATASET.read_text(encoding="utf-8"))
    rows = [evaluate(case) for case in data["cases"]]

    tp = sum(1 for r in rows if r["expected"] and r["detected"])
    fp = sum(1 for r in rows if not r["expected"] and r["detected"])
    fn = sum(1 for r in rows if r["expected"] and not r["detected"])
    tn = sum(1 for r in rows if not r["expected"] and not r["detected"])
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    accuracy = sum(1 for r in rows if r["correct"]) / len(rows) if rows else 0.0

    type_ok = sum(1 for r in rows if r["type_correct"])
    lines = [
        "# 主动反证检索 / 冲突裁决基准评测",
        "",
        f"数据集：`eval/datasets/conflict_pairs.json` v{data['version']}，{len(rows)} 组标注配对。",
        "纯离线确定性评测：不调用 LLM / 向量索引 / 运行中服务。",
        "正向 case 除检出冲突外，还要求 `type` 与标注一致。",
        "",
        "| case | topic | 期望 | 检出 | 冲突数 | 类型 | 期望类型 | 账本 rebut/mixed | 正确 |",
        "|---|---|---|---:|---:|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['id']} | {r['topic']} | {'是' if r['expected'] else '否'} | "
            f"{'是' if r['detected'] else '否'} | {r['conflicts']} | "
            f"{r['type'] or '-'} | {r['expect_type'] or '-'} | "
            f"{'是' if r['ledger_rebut_or_mixed'] else '否'} | "
            f"{'✓' if r['correct'] else '✗'} |"
        )
    lines += [
        "",
        "## 汇总",
        "",
        "| 指标 | 值 |",
        "|---|---:|",
        f"| TP / FP / FN / TN | {tp} / {fp} / {fn} / {tn} |",
        f"| Precision | {precision:.1%} |",
        f"| Recall | {recall:.1%} |",
        f"| Accuracy | {accuracy:.1%} |",
        f"| 冲突类型准确率 | {type_ok}/{len(rows)} |",
        f"| 检出冲突的 case 中账本含 rebut/mixed | "
        f"{sum(1 for r in rows if r['detected'] and r['ledger_rebut_or_mixed'])}/{tp if tp else 0} |",
        f"| 反方 claim 引用真实证据 | "
        f"{sum(1 for r in rows if r['detected'] and r['rebut_evidence_valid'])}/{tp if tp else 0} |",
        "",
        f"门禁：precision >= {args.min_precision:.0%}，recall >= {args.min_recall:.0%}。",
    ]
    output = "\n".join(lines)

    if not args.no_write:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "summary.json").write_text(
            json.dumps(
                {
                    "dataset_version": data["version"],
                    "cases": len(rows),
                    "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                    "precision": round(precision, 4),
                    "recall": round(recall, 4),
                    "accuracy": round(accuracy, 4),
                    "type_correct": type_ok,
                    "rows": rows,
                },
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )
        (OUT / "summary.md").write_text(output + "\n", encoding="utf-8")
    print(output)

    # 类型必须全对：否则「检出了但判错类型」也能混过门禁，失去回归价值。
    ok = (
        precision >= args.min_precision
        and recall >= args.min_recall
        and type_ok == len(rows)
    )
    if not ok:
        print(
            f"\nFAIL: precision={precision:.1%} recall={recall:.1%} "
            f"type={type_ok}/{len(rows)} 未达门禁",
            file=sys.stderr,
        )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
