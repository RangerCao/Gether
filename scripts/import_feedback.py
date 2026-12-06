"""把前端导出的反馈 JSONL 合并到评测集，按 task_id 去重。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "eval" / "datasets" / "feedback.jsonl"


def main() -> int:
    if len(sys.argv) != 2:
        print("用法：python scripts/import_feedback.py <feedback.jsonl>", file=sys.stderr)
        return 2

    source = Path(sys.argv[1]).expanduser()
    if not source.exists():
        print(f"找不到文件：{source}", file=sys.stderr)
        return 1

    records: dict[str, dict] = {}
    if TARGET.exists():
        for line in TARGET.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("task_id"):
                records[item["task_id"]] = item

    added = 0
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not item.get("task_id") or not item.get("vote"):
            continue
        records[item["task_id"]] = item
        added += 1

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in records.values()) + "\n",
        encoding="utf-8",
    )
    print(f"导入 {added} 条，评测集共 {len(records)} 条：{TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
