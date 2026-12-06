"""Claim-Evidence 语义支持判定（LLM-as-judge），支持离线 mock 后端。

与 `audit_claim_support.py` 的区别
--------------------------------
`audit_claim_support.py` 已经能用真实 LLM 判定 supported/partial/
unsupported/contradicted，但它**必须连接运行中的服务 + LLM API**，
因此无法进 CI、无法复现、结果也不做门禁。

本模块把「判定器」抽象成可注入的接口：

- ``LLMBackend``：复用 `audit_claim_support.audit_batch` 的真实 LLM 判定；
- ``MockBackend``：纯确定性规则（词面重叠 + 数字 + 否定 + 证据缺失），
  无需网络/密钥/运行中服务，让 CI 能验证**整条判定链路**并复现结果。

两种后端输出同一 schema（relation + reason），因此门禁逻辑共用。
Mock 的定位不是「替代语义判断」，而是「让判定链路可回归、可离线验证」；
线上真实指标仍应跑 LLM 后端。

**口径边界（重要）**：`--backend mock` 在历史研报上算出的 support rate 是
「词面重叠代理值」，不是研报质量指标，不能拿来当门禁或写进指标表。
CI 的硬门禁是 `--self-test`：用 `eval/datasets/claim_judge_golden.json`
的人工标注验证判定链路，要求 100% 一致。

本模块只依赖标准库；`audit_claim_support` 只在 `--backend llm` 时惰性导入，
因此 CI 的评测门禁 job 无需安装执行层依赖。

用法：
    python eval/scripts/judge_claim_support.py --self-test          # CI 硬门禁
    python eval/scripts/judge_claim_support.py --backend mock        # 链路 smoke
    python eval/scripts/judge_claim_support.py --backend mock --no-write
    python eval/scripts/judge_claim_support.py --backend llm        # 需 LLM 配置
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "executor"))

REPORT_DIR = ROOT / "eval/results/report_quality"
OUT = ROOT / "eval/results/claim_judge"
GOLDEN = ROOT / "eval/datasets/claim_judge_golden.json"
SKIP_FILES = {"summary.json", "claim_support.json"}

RELATIONS = ("supported", "partial", "unsupported", "contradicted", "no_evidence")

NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
NEGATIONS = ("不是", "不会", "没有", "并未", "不再", "不能", "无法", "否认", "不同意")


def _normalize(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?；;：:（）()\[\]【】\"]", "", text or "")


def _char_overlap(left: str, right: str) -> float:
    a, b = set(_normalize(left)), set(_normalize(right))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class MockBackend:
    """确定性判定器：可离线复现，用于 CI 验证判定链路。

    规则（故意简单、可审计）：
    - 无绑定证据 → no_evidence
    - 数字不一致 / 否定极性相反 → contradicted
    - 词面重叠高 → supported；中等 → partial；低 → unsupported
    """

    name = "mock"

    def judge(self, row: dict) -> dict:
        text = str(row.get("text") or "")
        quotes = [str(q) for q in row.get("quotes") or [] if q]
        if not quotes:
            return {"relation": "no_evidence", "reason": "未绑定证据原文"}
        claim_numbers = set(NUMBER_RE.findall(text))
        quote_numbers = set().union(*(set(NUMBER_RE.findall(q)) for q in quotes))
        if claim_numbers and quote_numbers and not (claim_numbers & quote_numbers):
            return {"relation": "contradicted", "reason": "数字与证据不一致"}
        claim_neg = any(t in text for t in NEGATIONS)
        quote_neg = any(t in q for t in NEGATIONS for q in quotes)
        if claim_neg != quote_neg:
            return {"relation": "contradicted", "reason": "否定极性相反"}
        score = max(_char_overlap(text, q) for q in quotes)
        if score >= 0.45:
            return {"relation": "supported", "reason": f"词面重叠 {score:.2f}"}
        if score >= 0.22:
            return {"relation": "partial", "reason": f"词面重叠 {score:.2f}"}
        return {"relation": "unsupported", "reason": f"词面重叠 {score:.2f}"}


class LLMBackend:  # pragma: no cover - 需要真实 LLM 配置
    """复用现有 audit_claim_support 的 LLM 判定（语义级）。"""

    name = "llm"

    def __init__(self) -> None:
        from app.core.config import get_settings
        from app.llm.factory import build_llm_client

        self.settings = get_settings()
        self.client = build_llm_client(self.settings)

    async def judge_batch(self, rows: list[dict]) -> dict[str, dict]:
        sys.path.insert(0, str(ROOT / "eval" / "scripts"))
        from audit_claim_support import audit_batch

        return await audit_batch(self.client, rows)

    async def aclose(self) -> None:
        await self.client.aclose()


def build_rows(report: dict) -> list[dict]:
    """把研报拆成 claim → 绑定证据原文的判定行。

    与 `audit_claim_support.build_claim_rows` 口径完全一致（citations 索引 +
    ledger 反查 + 去重 + quote 截断 700 字），但在本模块内实现，避免为了
    离线门禁而导入执行层的 pydantic/LLM 依赖。
    """
    citations = {item["evidence_id"]: item for item in report.get("citations", [])}
    ledger_by_claim: dict[str, list[str]] = {}
    for entry in report.get("ledger", []):
        evidence_id = entry.get("evidence_id")
        if evidence_id:
            ledger_by_claim.setdefault(entry["claim_id"], []).append(evidence_id)
    rows = []
    for claim in report.get("claims", []):
        evidence_ids = list(dict.fromkeys(ledger_by_claim.get(claim["claim_id"], [])))
        quotes = [
            (citations[evidence_id].get("quote") or "")[:700]
            for evidence_id in evidence_ids
            if evidence_id in citations
        ]
        rows.append(
            {
                "claim_id": claim["claim_id"],
                "text": claim["text"],
                "evidence_ids": evidence_ids,
                "quotes": quotes,
            }
        )
    return rows


def check_golden(backend: MockBackend | None = None) -> dict:
    """用人工标注 fixture 验证判定链路，返回可门禁的结构化结果。"""
    backend = backend or MockBackend()
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    cases = data["cases"]
    failures = []
    counts: dict[str, int] = {}
    for case in cases:
        result = backend.judge(
            {"text": case["text"], "quotes": case.get("quotes") or []}
        )
        relation = result.get("relation", "")
        counts[relation] = counts.get(relation, 0) + 1
        if relation not in RELATIONS:
            failures.append(f"{case['id']}: 非法 relation {relation!r}")
        elif relation != case["expected"]:
            failures.append(
                f"{case['id']}: 期望 {case['expected']}，实得 {relation}"
                f"（{result.get('reason', '')}）"
            )
    return {
        "backend": backend.name,
        "total": len(cases),
        "passed": len(cases) - len(failures),
        "accuracy": (len(cases) - len(failures)) / len(cases) if cases else 0.0,
        "counts": counts,
        "failures": failures,
    }


def evaluate_report(task_id: str, report: dict, backend: MockBackend) -> dict:
    rows = build_rows(report)
    items = []
    counts: dict[str, int] = {}
    for row in rows:
        result = backend.judge(row)
        relation = result.get("relation", "unsupported")
        if relation not in RELATIONS:
            relation = "unsupported"
        counts[relation] = counts.get(relation, 0) + 1
        items.append(
            {
                "claim_id": row["claim_id"],
                "claim": row["text"],
                "relation": relation,
                "reason": result.get("reason", ""),
            }
        )
    total = len(items)
    supported = counts.get("supported", 0)
    partial = counts.get("partial", 0)
    return {
        "task_id": task_id,
        "backend": backend.name,
        "claims": total,
        "counts": counts,
        "support_rate": (supported + partial) / total if total else 0.0,
        "strict_support_rate": supported / total if total else 0.0,
        "no_evidence_rate": counts.get("no_evidence", 0) / total if total else 0.0,
        "items": items,
    }


def run_mock() -> list[dict]:
    backend = MockBackend()
    output = []
    for path in sorted(REPORT_DIR.glob("*.json")):
        if path.name in SKIP_FILES:
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        output.append(evaluate_report(path.stem, report, backend))
    return output


async def run_llm() -> list[dict]:  # pragma: no cover
    backend = LLMBackend()
    output = []
    try:
        for path in sorted(REPORT_DIR.glob("*.json")):
            if path.name in SKIP_FILES:
                continue
            report = json.loads(path.read_text(encoding="utf-8"))
            rows = build_rows(report)
            by_id = await backend.judge_batch(rows)
            items, counts = [], {}
            for row in rows:
                item = by_id.get(
                    row["claim_id"],
                    {"relation": "unsupported", "reason": "审计模型未返回结果"},
                )
                relation = item.get("relation", "unsupported")
                if relation not in RELATIONS:
                    relation = "unsupported"
                counts[relation] = counts.get(relation, 0) + 1
                items.append(
                    {
                        "claim_id": row["claim_id"],
                        "claim": row["text"],
                        "relation": relation,
                        "reason": item.get("reason", ""),
                    }
                )
            total = len(items)
            supported = counts.get("supported", 0)
            partial = counts.get("partial", 0)
            output.append(
                {
                    "task_id": path.stem,
                    "backend": "llm",
                    "claims": total,
                    "counts": counts,
                    "support_rate": (supported + partial) / total if total else 0.0,
                    "strict_support_rate": supported / total if total else 0.0,
                    "no_evidence_rate": counts.get("no_evidence", 0) / total if total else 0.0,
                    "items": items,
                }
            )
    finally:
        await backend.aclose()
    return output


def _write(path: Path, content: str) -> None:
    """显式 LF 写入：让 CI(Linux) 与本地(Windows) 产物字节一致，避免行尾 diff。"""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def write_output(rows: list[dict]) -> str:
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / "judge_results.json", json.dumps(rows, ensure_ascii=False, indent=2))
    backend = rows[0]["backend"] if rows else "mock"
    lines = [
        "# Claim-Evidence 判定（离线可复现）",
        "",
        f"后端：`{backend}`。",
        "",
        (
            "> **口径说明**：`mock` 是确定性词面规则，只用于验证判定链路与输出 schema；"
            "下面的 support rate 是**词面重叠代理值，不是研报质量指标**，不参与门禁、"
            "不写入 README 指标表。语义级质量指标请运行 `--backend llm`。"
        ),
        "",
        "| task | claims | supported | partial | unsupported | contradicted | no evidence | support rate |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        c = r["counts"]
        lines.append(
            f"| {r['task_id'][:8]} | {r['claims']} | {c.get('supported', 0)} | "
            f"{c.get('partial', 0)} | {c.get('unsupported', 0)} | "
            f"{c.get('contradicted', 0)} | {c.get('no_evidence', 0)} | "
            f"{r['support_rate']:.2%} |"
        )
    total_claims = sum(r["claims"] for r in rows)
    agg_support = sum(r["support_rate"] * r["claims"] for r in rows)
    lines.append("")
    if total_claims:
        lines.append(
            f"合计 {total_claims} 条 claim，词面重叠代理 support rate "
            f"{agg_support / total_claims:.2%}（非质量指标）"
        )
    else:
        lines.append("无样本")
    lines.append("")
    text = "\n".join(lines)
    _write(OUT / "summary.md", text)
    return text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=("mock", "llm"), default="mock")
    parser.add_argument("--self-test", action="store_true", help="跑 golden fixture 判定链路回归")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        result = check_golden()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["failures"]:
            print("判定链路回归失败", file=sys.stderr)
            return 1
        print(f"判定链路回归通过：{result['passed']}/{result['total']}")
        return 0

    rows = asyncio.run(run_llm()) if args.backend == "llm" else run_mock()
    if not rows:
        print("无评测样本", file=sys.stderr)
        return 1
    if args.no_write:
        text = json.dumps(
            [
                {
                    "task": r["task_id"][:8],
                    "claims": r["claims"],
                    "support_rate": round(r["support_rate"], 4),
                }
                for r in rows
            ],
            ensure_ascii=False,
        )
    else:
        text = write_output(rows)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
