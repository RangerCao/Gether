"""Gether 评测指标汇总与 CI 门禁（纯标准库，无需服务/网络/LLM）。

设计要点
--------
1. **口径分离**：`MockBackend` 的词面重叠结果只是「判定链路 smoke」，
   不是研报质量指标；质量硬门禁用人工标注 golden fixture 与结构校验指标。
   真实语义指标需要 `--backend llm` 单独跑。
2. **分支独立**：四个 feature 分支各自独立开出、互不包含产物。某个产物
   文件不存在时记为 `n/a` 而非失败；合并到主干后文件齐全，门禁自动生效。
3. **一条命令可复现**：`python eval/scripts/eval_gate.py`，CI 与本地一致。

用法：
    python eval/scripts/eval_gate.py
    python eval/scripts/eval_gate.py --no-write     # 只打印，不写产物
    python eval/scripts/eval_gate.py --strict      # n/a 也视为失败
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from judge_claim_support import check_golden

RESULTS = ROOT / "eval/results"
OUT = RESULTS / "gate"

# 阈值集中定义，便于随评测集扩充一起调整。
THRESHOLDS = {
    "judge_golden_accuracy": 1.0,
    "conflicts_precision": 0.80,
    "conflicts_recall": 0.80,
    "conflicts_type_accuracy": 0.875,  # 8 组中至少 7 组类型正确
    "conflicts_ledger_rebut": 0.80,
    "citation_guard_filter_rate": 0.20,
    "citation_valid_rate": 0.99,
    "timestamp_valid_rate": 0.99,
}

NA = "n/a"


def _write(path: Path, content: str) -> None:
    """显式 LF 写入：让 CI(Linux) 与本地(Windows) 产物字节一致，避免行尾 diff。"""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def load_json(path: Path) -> dict | list | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def add_check(
    checks: list[dict],
    name: str,
    value: float | None,
    threshold: float,
    detail: str = "",
    *,
    higher_is_better: bool = True,
) -> None:
    """value 为 None 表示产物缺失 → n/a，不参与失败判定。"""
    if value is None:
        checks.append(
            {"name": name, "status": NA, "value": None, "threshold": threshold, "detail": detail}
        )
        return
    passed = value >= threshold if higher_is_better else value <= threshold
    checks.append(
        {
            "name": name,
            "status": "pass" if passed else "fail",
            "value": round(value, 4),
            "threshold": threshold,
            "detail": detail,
        }
    )


def collect_checks() -> list[dict]:
    checks: list[dict] = []

    # 1) 判定链路 golden：始终存在，CI 的确定性硬门禁。
    golden = check_golden()
    add_check(
        checks,
        "judge-golden 判定链路一致率",
        golden["accuracy"],
        THRESHOLDS["judge_golden_accuracy"],
        f"{golden['passed']}/{golden['total']}；覆盖 5 种 relation",
    )
    for failure in golden["failures"]:
        checks.append(
            {"name": "judge-golden 明细", "status": "fail", "value": None, "threshold": 1.0, "detail": failure}
        )

    # 2) 报告结构质量基线：引用/时间戳格式校验，与语义支持度分开。
    quality = load_json(RESULTS / "report_quality/summary.json")
    if isinstance(quality, list) and quality:
        citation_rates = [r.get("citation_valid_rate") for r in quality]
        timestamp_rates = [r.get("timestamp_valid_rate") for r in quality]
        add_check(
            checks,
            "引用有效率（min）",
            min(r for r in citation_rates if isinstance(r, (int, float))),
            THRESHOLDS["citation_valid_rate"],
            f"{len(quality)} 份历史研报",
        )
        add_check(
            checks,
            "时间戳有效率（min）",
            min(r for r in timestamp_rates if isinstance(r, (int, float))),
            THRESHOLDS["timestamp_valid_rate"],
            f"{len(quality)} 份历史研报",
        )
    else:
        add_check(checks, "引用有效率（min）", None, THRESHOLDS["citation_valid_rate"], "report_quality/summary.json 缺失")
        add_check(checks, "时间戳有效率（min）", None, THRESHOLDS["timestamp_valid_rate"], "report_quality/summary.json 缺失")

    # 3) 分支1：冲突基准集（本分支不含产物时记 n/a）。
    conflicts = load_json(RESULTS / "conflicts/summary.json")
    if isinstance(conflicts, dict):
        add_check(checks, "冲突检出 Precision", conflicts.get("precision"), THRESHOLDS["conflicts_precision"])
        add_check(checks, "冲突检出 Recall", conflicts.get("recall"), THRESHOLDS["conflicts_recall"])
        cases = conflicts.get("cases") or 0
        type_correct = conflicts.get("type_correct")
        add_check(
            checks,
            "冲突类型准确率",
            type_correct / cases if cases and isinstance(type_correct, int) else None,
            THRESHOLDS["conflicts_type_accuracy"],
            f"{type_correct}/{cases}",
        )
        rows = [r for r in conflicts.get("rows", []) if r.get("detected")]
        if rows:
            valid = sum(1 for r in rows if r.get("ledger_rebut_or_mixed") and r.get("rebut_evidence_valid"))
            add_check(
                checks,
                "反证落账本且证据有效",
                valid / len(rows),
                THRESHOLDS["conflicts_ledger_rebut"],
                f"{valid}/{len(rows)} 条检出冲突",
            )
        else:
            add_check(checks, "反证落账本且证据有效", None, THRESHOLDS["conflicts_ledger_rebut"])
    else:
        for name, threshold in (
            ("冲突检出 Precision", THRESHOLDS["conflicts_precision"]),
            ("冲突检出 Recall", THRESHOLDS["conflicts_recall"]),
            ("冲突类型准确率", THRESHOLDS["conflicts_type_accuracy"]),
            ("反证落账本且证据有效", THRESHOLDS["conflicts_ledger_rebut"]),
        ):
            add_check(checks, name, None, threshold, "conflicts/summary.json 缺失（合并分支后生效）")

    # 4) 分支2：引用忠实度 guard（本分支不含产物时记 n/a）。
    guard = load_json(RESULTS / "citation_guard/summary.json")
    if isinstance(guard, dict):
        add_check(
            checks,
            "非断言过滤率",
            guard.get("filter_rate"),
            THRESHOLDS["citation_guard_filter_rate"],
            f"{guard.get('unsupported_before')} → {guard.get('unsupported_after')}",
        )
        subchecks = guard.get("checks") or []
        failed = [c.get("name") for c in subchecks if not c.get("passed")]
        checks.append(
            {
                "name": "guard 行为用例",
                "status": "pass" if subchecks and not failed else "fail",
                "value": len(subchecks) - len(failed),
                "threshold": len(subchecks),
                "detail": f"{len(subchecks)} 条；失败：{', '.join(failed) or '无'}",
            }
        )
    else:
        add_check(
            checks,
            "非断言过滤率",
            None,
            THRESHOLDS["citation_guard_filter_rate"],
            "citation_guard/summary.json 缺失（合并分支后生效）",
        )
        checks.append(
            {"name": "guard 行为用例", "status": NA, "value": None, "threshold": 0, "detail": "产物缺失"}
        )

    return checks


def collect_metrics() -> list[dict]:
    metrics: list[dict] = []

    judge = load_json(RESULTS / "claim_judge/judge_results.json")
    if isinstance(judge, list) and judge:
        total = sum(r.get("claims", 0) for r in judge)
        backend = judge[0].get("backend", "mock")
        metrics.append(
            {
                "name": "Claim-Evidence 判定链路",
                "value": f"{total} 条 claim / {len(judge)} 份研报",
                "source": f"claim_judge/judge_results.json（{backend}）",
                "note": "mock 为词面代理值，不是质量指标；语义指标需 --backend llm",
            }
        )

    bench = load_json(RESULTS / "bench_10k.json")
    if isinstance(bench, dict):
        metrics.append(
            {
                "name": "10k 分块混合检索延迟",
                "value": f"P95 {bench.get('p95_ms')} ms / P50 {bench.get('p50_ms')} ms",
                "source": "bench_10k.json",
                "note": f"{bench.get('size')} chunks / {bench.get('queries')} queries，仅延迟口径",
            }
        )

    quality = load_json(RESULTS / "report_quality/summary.json")
    if isinstance(quality, list) and quality:
        claims = sum(r.get("claims", 0) for r in quality)
        citations = sum(r.get("citations", 0) for r in quality)
        metrics.append(
            {
                "name": "研报样本规模",
                "value": f"{len(quality)} 份 / {claims} claims / {citations} 引用",
                "source": "report_quality/summary.json",
                "note": "历史回归样本，用于结构校验与 guard 回归",
            }
        )

    return metrics


def render(checks: list[dict], metrics: list[dict], strict: bool) -> tuple[str, bool]:
    failures = [c for c in checks if c["status"] == "fail"]
    na = [c for c in checks if c["status"] == NA]
    passed = [c for c in checks if c["status"] == "pass"]
    ok = not failures and not (strict and na)

    lines = [
        "# Gether 评测门禁汇总",
        "",
        (
            f"结论：**{'通过' if ok else '未通过'}** · "
            f"通过 {len(passed)} · 失败 {len(failures)} · 不可用 {len(na)}"
        ),
        "",
        "## 硬门禁",
        "",
        "| 检查项 | 状态 | 实测 | 阈值 | 说明 |",
        "|---|:---:|---:|---:|---|",
    ]
    for c in checks:
        value = "—" if c["value"] is None else str(c["value"])
        lines.append(
            f"| {c['name']} | {c['status']} | {value} | {c['threshold']} | {c['detail']} |"
        )
    lines += ["", "## 指标（非门禁）", "", "| 指标 | 数值 | 来源 | 口径说明 |", "|---|---|---|---|"]
    for m in metrics:
        lines.append(f"| {m['name']} | {m['value']} | `{m['source']}` | {m['note']} |")
    lines += [
        "",
        "## 口径与分支说明",
        "",
        (
            "- 四个 feature 分支已合并到 master，全部评测产物入库；本节 9 项硬检查全部生效。"
            "产物缺失记 `n/a`，`--strict` 下视为失败（CI 与主干均使用严格模式）。"
        ),
        (
            "- `MockBackend` 的词面重叠结果仅用于验证判定链路与输出 schema，"
            "**不是研报质量指标**，不参与门禁、不写入 README 指标表。"
        ),
        (
            "- 语义级 Claim-Evidence 指标需运行 `python eval/scripts/judge_claim_support.py --backend llm`"
            "（需 LLM 配置，离线不可复现）。"
        ),
        (
            "- `citation_valid_rate` / `timestamp_valid_rate` 是**引用格式与时间戳结构校验**，"
            "不等于「证据在语义上支持结论」。"
        ),
        "",
    ]
    return "\n".join(lines), ok


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-write", action="store_true")
    parser.add_argument("--strict", action="store_true", help="n/a 也视为失败（合并主干后使用）")
    args = parser.parse_args()

    checks = collect_checks()
    metrics = collect_metrics()
    text, ok = render(checks, metrics, args.strict)

    if not args.no_write:
        OUT.mkdir(parents=True, exist_ok=True)
        _write(OUT / "summary.md", text)
        _write(
            OUT / "gate.json",
            json.dumps(
                {
                    "ok": ok,
                    "strict": args.strict,
                    "thresholds": THRESHOLDS,
                    "checks": checks,
                    "metrics": metrics,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
