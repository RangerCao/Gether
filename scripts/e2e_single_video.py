"""单视频研报端到端验收（需要 executor 已启动）。

用法：
    python scripts/e2e_single_video.py --input BV1xx411c7mD
    python scripts/e2e_single_video.py --input https://www.bilibili.com/video/BV... --question "可信吗"

流程：建任务 → 轮询解析 → 生成大纲 → 生成研报 → 校验报告结构。
退出码：0 通过，1 断言失败，2 前置条件不满足（服务不可用/输入非法）。
"""

from __future__ import annotations

import argparse
import io
import sys
import time
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://localhost:8000"
EXPECTED_SECTIONS = 6
FALLBACK_TEXT = "现有证据不足"


def _print(message: str = "") -> None:
    print(message, flush=True)


def _fail(code: int, message: str) -> int:
    _print(f"[FAIL] {message}")
    return code


def _poll_task(
    client: httpx.Client, task_id: str, *, timeout_s: int, until: set[str]
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = client.get(f"/internal/tasks/{task_id}").json()
        status = str(last.get("status", ""))
        if status in until:
            return last
        if status == "FAILED":
            return last
        _print(
            f"  {status:<10} {last.get('progress', 0):>3}% "
            f"证据 {last.get('evidence_count', 0)}"
        )
        time.sleep(3)
    return last


def _check_report(report: dict[str, Any], video_id: str) -> list[str]:
    problems: list[str] = []
    if report.get("kind") != "single_video":
        problems.append(f"kind 不是 single_video：{report.get('kind')!r}")

    sections = report.get("sections") or []
    if len(sections) < EXPECTED_SECTIONS:
        problems.append(f"章节数 {len(sections)} < {EXPECTED_SECTIONS}")

    empty = [
        section.get("title")
        for section in sections
        if not str(section.get("content_md") or "").strip()
        or FALLBACK_TEXT in str(section.get("content_md") or "")
    ]
    if empty:
        problems.append(f"章节为空或降级：{', '.join(str(item) for item in empty)}")

    cited = [
        section
        for section in sections
        if "[ev:" in str(section.get("content_md") or "")
    ]
    if sections and len(cited) < len(sections) * 0.8:
        problems.append(f"仅 {len(cited)}/{len(sections)} 章包含引用")

    timeline = report.get("timeline") or []
    if not timeline:
        problems.append("timeline 为空")

    claims = report.get("claims") or []
    if not claims:
        problems.append("claims 为空")

    citations = report.get("citations") or []
    if not citations:
        problems.append("citations 为空")

    video = report.get("video") or {}
    if not video.get("source_video_id"):
        problems.append("video.source_video_id 为空")
    elif video_id and video["source_video_id"].lower() != video_id.lower():
        # av 链接会被统一成 bvid，这里只提示不判失败
        _print(
            f"  提示：报告视频 id={video['source_video_id']}，输入={video_id}"
        )
    return problems


def run(args: argparse.Namespace) -> int:
    timeout = httpx.Timeout(args.http_timeout, connect=10.0)
    with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=timeout) as client:
        try:
            health = client.get("/health").json()
        except (httpx.HTTPError, ValueError) as exc:  # 服务未启动 / 返回非 JSON
            return _fail(2, f"executor 不可用（{args.base_url}）：{exc}")
        _print(f"executor : {health.get('status')} · llm={health.get('llm_provider')}")

        try:
            created = client.post(
                "/internal/single/tasks",
                json={
                    "input": args.input,
                    "question": args.question,
                    "mode": args.mode,
                },
            )
        except httpx.HTTPError as exc:
            return _fail(2, f"创建任务失败：{exc}")
        if created.status_code >= 400:
            return _fail(2, f"创建任务失败：HTTP {created.status_code} {created.text[:300]}")

        body = created.json()
        task_id = body["task_id"]
        _print(f"task     : {task_id}")
        _print(f"video    : {body.get('video', {}).get('title') or '（标题未知）'}")

        started = time.monotonic()
        task = _poll_task(client, task_id, timeout_s=args.parse_timeout, until={"PLANNING"})
        if task.get("status") == "FAILED":
            return _fail(
                1,
                f"解析失败：{task.get('error_code')} {task.get('error_message')}",
            )
        if task.get("status") != "PLANNING":
            return _fail(1, f"解析超时，最后状态：{task.get('status')}")
        parse_s = time.monotonic() - started
        _print(f"解析完成 : {parse_s:.1f}s · 证据 {task.get('evidence_count', 0)}")

        planned = client.post(f"/internal/tasks/{task_id}/plan")
        if planned.status_code >= 400:
            return _fail(1, f"生成大纲失败：HTTP {planned.status_code} {planned.text[:300]}")
        plan = planned.json()
        outline = plan.get("outline") or []
        if len(outline) < EXPECTED_SECTIONS:
            return _fail(1, f"大纲章节数 {len(outline)} < {EXPECTED_SECTIONS}")

        started = time.monotonic()
        resumed = client.post(
            f"/internal/tasks/{task_id}/resume",
            json={"outline": outline, "approved": True},
        )
        if resumed.status_code >= 400:
            return _fail(1, f"生成研报失败：HTTP {resumed.status_code} {resumed.text[:300]}")
        result = resumed.json()
        generated_s = time.monotonic() - started
        if result.get("status") != "DONE":
            return _fail(1, f"研报未完成：{result.get('status')}")
        _print(
            f"研报完成 : {generated_s:.1f}s · claims={result.get('claims')} "
            f"ledger={result.get('ledger')} 引用={result.get('citation_stats')}"
        )

        report = client.get(f"/internal/tasks/{task_id}/report").json()
        problems = _check_report(report, args.input)
        quality = report.get("quality") or {}
        _print(
            f"报告     : {len(report.get('sections') or [])} 章 · "
            f"{len(report.get('timeline') or [])} 段 · "
            f"{len(report.get('claims') or [])} claims · "
            f"支撑率 {quality.get('support_rate')}"
        )
        for warning in result.get("warnings") or []:
            _print(f"  warning: {warning}")
        if problems:
            for problem in problems:
                _print(f"  - {problem}")
            return _fail(1, f"报告校验未通过（{len(problems)} 项）")
        _print("\n[OK] 单视频研报端到端通过")
        return 0


def main() -> int:
    if sys.platform == "win32":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    parser = argparse.ArgumentParser(description="单视频研报端到端验收")
    parser.add_argument("--input", required=True, help="BV 号或 B 站链接")
    parser.add_argument("--question", default=None, help="可选：针对视频的问题")
    parser.add_argument("--mode", default="fast", choices=["fast", "quality"])
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--parse-timeout", type=int, default=900)
    parser.add_argument("--http-timeout", type=int, default=1800)
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
