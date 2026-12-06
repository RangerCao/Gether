#!/usr/bin/env python3
"""端到端驱动：Discovery → 自动选片 → 解析 → 大纲 → 研报。

与前端 `api.ts` 对齐的 401 恢复契约（开发日志 P5-042）：任意请求返回 401 时
重新向 `/api/auth/token` 取 token 并重试一次；SSE 流同样刷新后重连。

端口不再写死：`--base-url` > `GETHER_E2E_BASE_URL` > `GOVERNOR_BASE_URL` >
`GOVERNOR_PORT` > 兜底 `http://localhost:8081`（一键脚本默认值）。启动前先做
`/api/health` 探活，避免打到被占用 / 错误实例后跑满 5 分钟才发现。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "eval/results/e2e"
USER = "11111111-1111-1111-1111-111111111111"

QUESTIONS = [
    "AI 编程工具真的能提升开发效率吗？",
    "人生第一辆车应不应该买二手？",
    "咖啡对健康到底是有益还是有害？",
]


def resolve_base_url(explicit: str | None) -> str:
    if explicit:
        return explicit.rstrip("/")
    for key in ("GETHER_E2E_BASE_URL", "GOVERNOR_BASE_URL"):
        value = os.environ.get(key)
        if value:
            return value.rstrip("/")
    port = os.environ.get("GOVERNOR_PORT")
    if port:
        return f"http://localhost:{port}"
    return "http://localhost:8081"


class ApiClient:
    """统一注入 Bearer token；401 时刷新 token 并重试一次（与前端一致）。"""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 180,
        max_auth_retries: int = 1,
    ) -> None:
        self.base = base_url.rstrip("/")
        self.client = httpx.Client(timeout=timeout)
        self.max_auth_retries = max_auth_retries
        self.token: str | None = None
        self.refreshes = 0

    def close(self) -> None:
        self.client.close()

    def _new_token(self) -> str:
        response = self.client.post(
            f"{self.base}/api/auth/token", json={"user_id": USER}
        )
        response.raise_for_status()
        self.token = response.json()["token"]
        return self.token

    def _headers(self) -> dict[str, str]:
        if not self.token:
            self._new_token()
        return {"Authorization": f"Bearer {self.token}"}

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        extra = dict(kwargs.pop("headers", None) or {})
        response = None
        for attempt in range(self.max_auth_retries + 1):
            headers = {**extra, **self._headers()}
            response = self.client.request(
                method, self.base + path, headers=headers, **kwargs
            )
            if response.status_code == 401 and attempt < self.max_auth_retries:
                self.refreshes += 1
                self.token = None
                continue
            break
        assert response is not None
        return response

    def sse(self, path: str, body: dict, *, timeout: float = 600) -> dict:
        """返回 {status, events, error}；401 时刷新 token 后重连一次。"""
        last_error = ""
        for attempt in range(self.max_auth_retries + 1):
            try:
                with self.client.stream(
                    "POST",
                    self.base + path,
                    headers=self._headers(),
                    json=body,
                    timeout=timeout,
                ) as response:
                    status = response.status_code
                    if status == 401:
                        last_error = response.read().decode("utf-8", "replace")[:500]
                        if attempt < self.max_auth_retries:
                            self.refreshes += 1
                            self.token = None
                            continue
                        return {"status": status, "events": [], "error": last_error}
                    if status != 200:
                        return {
                            "status": status,
                            "events": [],
                            "error": response.read().decode("utf-8", "replace")[:500],
                        }
                    events = [
                        line[7:]
                        for line in response.iter_lines()
                        if line.startswith("event: ")
                    ]
                    return {"status": status, "events": events, "error": None}
            except httpx.HTTPError as exc:
                return {
                    "status": 0,
                    "events": [],
                    "error": f"{type(exc).__name__}: {exc}",
                }
        return {
            "status": 401,
            "events": [],
            "error": last_error or "401 after token refresh",
        }

    def health(self) -> tuple[bool, str]:
        try:
            response = self.client.get(f"{self.base}/api/health", timeout=10)
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"
        if response.status_code == 200:
            return True, "ok"
        return False, f"HTTP {response.status_code}: {response.text[:200]}"


def run_once(api: ApiClient, question: str, args, out: Path) -> dict:
    answer: dict = {"question": question}
    started = time.time()
    try:
        healthy, detail = api.health()
        if not healthy:
            answer["error"] = {"health": detail}
            return answer

        discovery = api.request(
            "POST",
            "/api/discovery/sessions",
            json={"question": question, "max_videos": args.max_videos},
        ).json()
        candidates = discovery.get("selected") or []
        answer["discovery_id"] = discovery.get("session_id")
        answer["candidate_count"] = len(candidates)
        answer["candidate_titles"] = [
            item.get("title") for item in candidates
        ]
        if not candidates:
            answer["error"] = "no selected candidates"
            return answer

        confirmed = api.request(
            "POST",
            f"/api/discovery/sessions/{discovery['session_id']}/confirm",
            json={
                "selected_ids": [item["candidate_id"] for item in candidates]
            },
        ).json()
        task_id = confirmed["task_id"]
        answer["task_id"] = task_id

        deadline = time.time() + args.timeout
        task: dict = {}
        while time.time() < deadline:
            task = api.request("GET", f"/api/tasks/{task_id}").json()
            print(question, task.get("status"), task.get("progress"), flush=True)
            if task.get("status") in {"PLANNING", "DONE", "FAILED"}:
                break
            time.sleep(10 if task.get("status") == "PARSING" else 2)
        answer["parse_status"] = task.get("status")
        answer["parse_progress"] = task.get("progress")
        if task.get("status") == "FAILED":
            answer["error"] = {
                "code": task.get("error_code"),
                "message": task.get("error_message"),
            }
            return answer

        plan = api.request("POST", f"/api/tasks/{task_id}/plan")
        answer["plan_status"] = plan.status_code
        if plan.status_code != 200:
            answer["error"] = {"plan": plan.status_code, "body": plan.text[:500]}
            return answer
        plan_data = plan.json()
        answer["outline_count"] = len(plan_data.get("outline") or [])

        stream = api.sse(
            f"/api/tasks/{task_id}/resume/stream",
            {"outline": plan_data.get("outline"), "approved": True},
        )
        answer["stream_status"] = stream["status"]
        answer["stream_events"] = stream["events"][-30:]
        if stream["error"]:
            answer["stream_error"] = stream["error"]

        report = api.request("GET", f"/api/tasks/{task_id}/report").json()
        (out / f"{task_id}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        answer["report_sections"] = len(report.get("sections") or [])
        answer["report_claims"] = len(report.get("claims") or [])
        answer["report_citations"] = len(report.get("citations") or [])
        answer["ok"] = (
            answer["report_sections"] > 0 and answer["stream_status"] == 200
        )
    except Exception as exc:  # noqa: BLE001
        answer["error"] = {"type": type(exc).__name__, "message": str(exc)[:1000]}
    finally:
        answer["elapsed_seconds"] = round(time.time() - started, 1)
        answer["token_refreshes"] = api.refreshes
        answer.setdefault("ok", False)
    return answer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gether 端到端驱动")
    parser.add_argument("--base-url", default=None, help="governor 地址，默认按环境变量推导")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="产物目录")
    parser.add_argument("--max-videos", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--max-auth-retries", type=int, default=1)
    parser.add_argument("--question", action="append", default=[])
    return parser


def main() -> int:
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    questions = args.question or QUESTIONS
    base = resolve_base_url(args.base_url)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    api = ApiClient(base, max_auth_retries=args.max_auth_retries)
    try:
        healthy, detail = api.health()
        print(f"base: {base} | health: {'ok' if healthy else detail}", flush=True)
        if not healthy:
            print(
                "健康检查失败：请确认 --base-url 指向 governor"
                "（compose 默认 8080，一键脚本默认 8081）。",
                file=sys.stderr,
            )
            return 1
        results = []
        for question in questions:
            answer = run_once(api, question, args, out)
            results.append(answer)
            (out / "run.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        (out / "summary.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(results, ensure_ascii=False, indent=2))
    finally:
        api.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
