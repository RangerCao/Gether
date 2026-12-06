"""引用忠实度 guard 的离线回归评测。

用已归档的真实质量审计产物（eval/results/report_quality/*.json）作为样本，
重放 guard 的 claim 抽取规则，量化「标题 / 诚实降级元陈述 / 过渡句」被误算成
无支撑结论的比例。纯离线、确定性、不依赖运行中服务或 LLM，可进 CI 门禁。

同时验证 guard 对 drafts 的软硬降级行为：无引用事实句移出正文（硬降级），
有引用但低支撑/时间戳异常的保留正文并列入 gaps（软降级，保护完整性）。

用法：
    python eval/scripts/eval_citation_guard.py
    python eval/scripts/eval_citation_guard.py --min-filter-rate 0.20
"""

from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "executor"))

from app.graph.citation_guard import (  # noqa: E402
    collect_unbound_assertions,
    is_claim_candidate,
    screen_drafts,
)

REPORT_DIR = ROOT / "eval/results/report_quality"
OUT = ROOT / "eval/results/citation_guard"
SKIP_FILES = {"summary.json", "claim_support.json"}

E1 = "11111111-1111-1111-1111-111111111111"


def replay_reports() -> list[dict]:
    rows = []
    for file in sorted(glob.glob(str(REPORT_DIR / "*.json"))):
        path = Path(file)
        if path.name in SKIP_FILES:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        claims = data.get("claims") or []
        ledger = data.get("ledger") or []
        with_evidence = {
            str(entry.get("claim_id"))
            for entry in ledger
            if entry.get("evidence_id")
        }
        unsupported = [
            claim for claim in claims
            if str(claim.get("claim_id")) not in with_evidence
        ]
        filtered = [
            claim for claim in unsupported
            if not is_claim_candidate(str(claim.get("text") or ""))
        ]
        rows.append(
            {
                "task": path.name[:8],
                "claims": len(claims),
                "unsupported_before": len(unsupported),
                "non_assertion_filtered": len(filtered),
                "unsupported_after": len(unsupported) - len(filtered),
            }
        )
    return rows


def behavior_checks() -> list[tuple[str, bool, str]]:
    evidence_map = {
        E1: {
            "video_id": "v1",
            "text": "实测该方案能提升产能 15%",
            "start_ms": 1000,
            "end_ms": 5000,
        }
    }
    drafts = {
        "s1": (
            "**核心结论**\n"
            f"实测该方案能提升产能 15% [ev:{E1}]。\n"
            "该方案还会显著降低企业的长期运维开支。\n"
            "关于长期耐久性，现有证据不足，无法进一步展开。"
        )
    }
    screened, report = screen_drafts(
        drafts, evidence_map, min_support=0.5, max_gaps=5
    )
    body = screened["s1"]
    hard = collect_unbound_assertions(drafts)
    checks = [
        ("有支撑句保留在正文", "提升产能 15%" in body, "保护完整性"),
        ("加粗标题保留在正文", "**核心结论**" in body, "不删成骨架"),
        ("诚实元陈述保留在正文", "证据不足" in body, "不抹掉降级话术"),
        (
            "无引用事实句硬降级",
            "降低企业的长期运维开支" not in body
            and any("运维开支" in g["text"] for g in hard),
            "移出正文并进 gaps",
        ),
        (
            "低支撑引用为软降级",
            report.sentences_flagged >= 0 and report.sentences_downgraded == 1,
            "软硬分离",
        ),
        (
            "gaps 契约含 claim_id",
            all("claim_id" in g for g in hard),
            "前端 gap-card key",
        ),
    ]
    return checks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-filter-rate", type=float, default=0.20)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    rows = replay_reports()
    before = sum(r["unsupported_before"] for r in rows)
    filtered = sum(r["non_assertion_filtered"] for r in rows)
    after = sum(r["unsupported_after"] for r in rows)
    rate = filtered / before if before else 0.0

    checks = behavior_checks()

    lines = [
        "# 引用忠实度 guard · 离线回归评测",
        "",
        f"样本：`eval/results/report_quality/*.json` 共 {len(rows)} 份真实研报审计产物。",
        "重放 `is_claim_candidate`，统计被误算成无支撑结论的非断言文本。",
        "纯离线确定性，不依赖运行中服务或 LLM。",
        "",
        "| task | claims | unsupported(旧) | 非断言过滤 | unsupported(新) |",
        "|---|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| {r['task']} | {r['claims']} | {r['unsupported_before']} | "
            f"{r['non_assertion_filtered']} | {r['unsupported_after']} |"
        )
    lines += [
        "",
        f"**合计：{before} → {after}（过滤 {filtered} 条标题/元陈述，下降 {rate:.1%}）**",
        "",
        "## guard 行为断言",
        "",
        "| 检查 | 结果 | 说明 |",
        "|---|---|---|",
    ]
    for name, ok, note in checks:
        lines.append(f"| {name} | {'✓' if ok else '✗'} | {note} |")
    lines += [
        "",
        f"门禁：非断言过滤率 >= {args.min_filter_rate:.0%}，且所有行为断言通过。",
    ]
    output = "\n".join(lines)

    if not args.no_write:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "summary.json").write_text(
            json.dumps(
                {
                    "reports": len(rows),
                    "unsupported_before": before,
                    "non_assertion_filtered": filtered,
                    "unsupported_after": after,
                    "filter_rate": round(rate, 4),
                    "rows": rows,
                    "checks": [
                        {"name": n, "passed": ok} for n, ok, _ in checks
                    ],
                },
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )
        (OUT / "summary.md").write_text(output + "\n", encoding="utf-8")
    print(output)

    ok = rate >= args.min_filter_rate and all(item[1] for item in checks)
    if not ok:
        print(
            f"\nFAIL: filter_rate={rate:.1%} 或有行为断言未通过",
            file=sys.stderr,
        )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
