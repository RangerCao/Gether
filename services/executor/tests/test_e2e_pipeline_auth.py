"""e2e_pipeline 的 401 恢复契约回归测试（纯离线，不依赖 Docker / 真实网络）。

历史失败形态：eval/results/e2e/run.json 中 stream_status=401、ok=false。
根因是脚本全程复用一个 token，未跟随前端 P5-042 的「401 刷新 token」契约。
这里用本地 mock governor 复现「服务端 secret 轮换 → stream 401」，验证刷新后
重连可以走完 Discovery → 解析 → 大纲 → SSE → 研报。
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "eval/scripts"))
import e2e_pipeline  # noqa: E402


class _State:
    def __init__(self) -> None:
        self.valid_token: str | None = None
        self.issued = 0
        self.stream_calls = 0
        self.auth_failures = 0


class _Handler(BaseHTTPRequestHandler):
    @property
    def state(self) -> _State:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send(self, status: int, payload: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status: int, data: dict) -> None:
        self._send(
            status,
            json.dumps(data, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _authorized(self) -> bool:
        expected = f"Bearer {self.state.valid_token}"
        ok = self.headers.get("Authorization") == expected
        if not ok:
            self.state.auth_failures += 1
        return ok

    def _deny(self) -> None:
        self._json(
            401,
            {"detail": {"code": "UNAUTHORIZED", "message": "missing or invalid token"}},
        )

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/api/health":
            self._json(200, {"status": "ok"})
            return
        if not self._authorized():
            self._deny()
            return
        if path == "/api/tasks/t1":
            self._json(200, {"status": "PLANNING", "progress": 90})
            return
        if path == "/api/tasks/t1/report":
            self._json(
                200,
                {
                    "sections": [{"title": f"第 {i} 节"} for i in range(1, 7)],
                    "claims": [{"id": "c1"}],
                    "citations": [{"id": "e1"}],
                },
            )
            return
        self._json(404, {"detail": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        body = self._body()
        if path == "/api/auth/token":
            self.state.issued += 1
            self.state.valid_token = f"token-{self.state.issued}"
            self._json(
                200,
                {"user_id": body.get("user_id", ""), "token": self.state.valid_token},
            )
            return
        if not self._authorized():
            self._deny()
            return
        if path == "/api/discovery/sessions":
            self._json(
                200,
                {
                    "session_id": "s1",
                    "selected": [{"candidate_id": "c1", "title": "示例视频"}],
                },
            )
            return
        if path == "/api/discovery/sessions/s1/confirm":
            self._json(200, {"task_id": "t1"})
            return
        if path == "/api/tasks/t1/plan":
            self._json(200, {"outline": [{"title": "一"}, {"title": "二"}]})
            return
        if path == "/api/tasks/t1/resume/stream":
            self.state.stream_calls += 1
            if self.state.stream_calls == 1:
                # 模拟 governor 重启换了 JWT secret：旧 token 立刻失效。
                self.state.valid_token = "rotated-secret"
                self._deny()
                return
            sse = (
                b"event: state\n"
                b'data: {"status":"RUNNING"}\n\n'
                b"event: done\n"
                b'data: {"status":"DONE"}\n\n'
            )
            self._send(200, sse, "text/event-stream; charset=utf-8")
            return
        self._json(404, {"detail": "not found"})


@pytest.fixture
def mock_governor():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.state = _State()  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", server.state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _args() -> SimpleNamespace:
    return SimpleNamespace(max_videos=2, timeout=30)


def test_stream_401_is_recovered_by_token_refresh(mock_governor, tmp_path) -> None:
    base, state = mock_governor
    api = e2e_pipeline.ApiClient(base, max_auth_retries=1)
    try:
        answer = e2e_pipeline.run_once(api, "契约测试问题", _args(), tmp_path)
    finally:
        api.close()

    assert answer["parse_status"] == "PLANNING"
    assert answer["plan_status"] == 200
    assert answer["outline_count"] == 2
    assert answer["stream_status"] == 200
    assert answer["stream_events"] == ["state", "done"]
    assert answer["report_sections"] == 6
    assert answer["ok"] is True
    assert answer["token_refreshes"] >= 1
    assert state.stream_calls == 2
    assert (tmp_path / "t1.json").is_file()


def test_without_retry_reproduces_historical_failure(mock_governor, tmp_path) -> None:
    """关闭刷新即复现 eval/results/e2e/run.json 的 stream_status=401 / ok=false。"""
    base, state = mock_governor
    api = e2e_pipeline.ApiClient(base, max_auth_retries=0)
    try:
        answer = e2e_pipeline.run_once(api, "历史形态复现", _args(), tmp_path)
    finally:
        api.close()

    assert answer["stream_status"] == 401
    assert answer["ok"] is False
    assert answer["token_refreshes"] == 0
    assert state.stream_calls == 1
    assert "UNAUTHORIZED" in answer.get("stream_error", "")


def test_resolve_base_url_priority(monkeypatch) -> None:
    monkeypatch.delenv("GETHER_E2E_BASE_URL", raising=False)
    monkeypatch.delenv("GOVERNOR_BASE_URL", raising=False)
    monkeypatch.delenv("GOVERNOR_PORT", raising=False)
    assert e2e_pipeline.resolve_base_url("http://explicit:9999/") == "http://explicit:9999"
    monkeypatch.setenv("GOVERNOR_PORT", "8081")
    assert e2e_pipeline.resolve_base_url(None) == "http://localhost:8081"
    monkeypatch.setenv("GOVERNOR_BASE_URL", "http://from-env:8080")
    assert e2e_pipeline.resolve_base_url(None) == "http://from-env:8080"
    monkeypatch.setenv("GETHER_E2E_BASE_URL", "http://override:7000")
    assert e2e_pipeline.resolve_base_url(None) == "http://override:7000"


def test_health_failure_short_circuits(tmp_path) -> None:
    """打错端口时立刻失败，不再跑满 5 分钟才在 stream 上报 401。"""
    fake = SimpleNamespace(
        health=lambda: (False, "HTTP 404: not gether"),
        request=None,
        sse=None,
        refreshes=0,
        close=lambda: None,
    )
    answer = e2e_pipeline.run_once(fake, "健康检查", _args(), tmp_path)
    assert answer["error"]["health"] == "HTTP 404: not gether"
    assert answer.get("ok") is False


def test_main_entrypoint_writes_ok_result(mock_governor, tmp_path, monkeypatch) -> None:
    """真实命令行入口：产物 run.json / summary.json 中 ok=true、stream=200。"""
    base, _state = mock_governor
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "e2e_pipeline.py",
            "--base-url",
            base,
            "--out",
            str(tmp_path),
            "--question",
            "命令行入口验证",
            "--timeout",
            "30",
        ],
    )
    assert e2e_pipeline.main() == 0
    run = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert len(run) == 1
    assert run[0]["ok"] is True
    assert run[0]["stream_status"] == 200
    assert run[0]["token_refreshes"] >= 1
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary == run
