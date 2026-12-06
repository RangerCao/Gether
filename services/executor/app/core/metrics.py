"""Prometheus 指标：HTTP、解析阶段、LLM 用量/成本、失败码、SSE 连接。"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter(
    "gether_http_requests_total",
    "HTTP 请求数",
    ["method", "path", "status"],
)
HTTP_LATENCY = Histogram(
    "gether_http_request_duration_seconds",
    "HTTP 请求耗时",
    ["method", "path"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)

STAGE_LATENCY = Histogram(
    "gether_stage_duration_seconds",
    "任务阶段耗时",
    ["stage"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600),
)
STAGE_FAILURES = Counter(
    "gether_stage_failures_total",
    "任务阶段失败数",
    ["stage", "code"],
)

LLM_REQUESTS = Counter(
    "gether_llm_requests_total",
    "LLM 调用数",
    ["provider", "role", "status"],
)
LLM_TOKENS = Counter(
    "gether_llm_tokens_total",
    "LLM token 数",
    ["provider", "role", "kind"],
)
LLM_COST = Counter(
    "gether_llm_cost_usd_total",
    "LLM 估算成本（USD）",
    ["provider", "role"],
)

TASK_FAILURES = Counter(
    "gether_task_failures_total",
    "任务失败数",
    ["code"],
)

SSE_CONNECTIONS = Gauge(
    "gether_sse_connections",
    "当前 SSE 连接数",
)


def observe_http(method: str, path: str, status: int, seconds: float) -> None:
    HTTP_REQUESTS.labels(method=method, path=path, status=str(status)).inc()
    HTTP_LATENCY.labels(method=method, path=path).observe(max(seconds, 0.0))


def observe_stage(stage: str, seconds: float) -> None:
    STAGE_LATENCY.labels(stage=stage).observe(max(seconds, 0.0))


def record_stage_failure(stage: str, code: str) -> None:
    STAGE_FAILURES.labels(stage=stage, code=code).inc()


def record_task_failure(code: str) -> None:
    TASK_FAILURES.labels(code=code or "UNKNOWN").inc()


def record_llm_request(provider: str, role: str, status: str) -> None:
    LLM_REQUESTS.labels(provider=provider, role=role, status=status).inc()


def record_llm_usage(
    provider: str,
    role: str,
    *,
    prompt_tokens: int,
    completion_tokens: int,
    input_cost_per_1k: float = 0.0,
    output_cost_per_1k: float = 0.0,
) -> None:
    prompt = max(int(prompt_tokens or 0), 0)
    completion = max(int(completion_tokens or 0), 0)
    if prompt:
        LLM_TOKENS.labels(provider=provider, role=role, kind="prompt").inc(prompt)
    if completion:
        LLM_TOKENS.labels(provider=provider, role=role, kind="completion").inc(completion)
    cost = (
        prompt / 1000 * max(input_cost_per_1k, 0.0)
        + completion / 1000 * max(output_cost_per_1k, 0.0)
    )
    if cost:
        LLM_COST.labels(provider=provider, role=role).inc(cost)
