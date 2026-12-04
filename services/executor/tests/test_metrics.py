"""Prometheus 指标埋点与 /metrics 输出。"""

from __future__ import annotations

import pytest

from app.api.routes import metrics_endpoint
from app.core.metrics import (
    LLM_COST,
    SSE_CONNECTIONS,
    STAGE_LATENCY,
    TASK_FAILURES,
    observe_stage,
    record_llm_usage,
    record_task_failure,
)


@pytest.mark.asyncio
async def test_metrics_endpoint_exposes_prometheus_text():
    response = await metrics_endpoint()
    body = response.body.decode("utf-8")
    assert "gether_http_requests_total" in body
    assert "gether_llm_tokens_total" in body
    assert "gether_sse_connections" in body


def test_stage_and_failure_metrics_increment():
    before = STAGE_LATENCY.labels(stage="test_stage")._sum.get()
    observe_stage("test_stage", 1.25)
    assert STAGE_LATENCY.labels(stage="test_stage")._sum.get() == before + 1.25

    before = TASK_FAILURES.labels(code="TEST_CODE")._value.get()
    record_task_failure("TEST_CODE")
    assert TASK_FAILURES.labels(code="TEST_CODE")._value.get() == before + 1


def test_llm_usage_counts_tokens_and_cost():
    record_llm_usage(
        "mock",
        "writer",
        prompt_tokens=1000,
        completion_tokens=500,
        input_cost_per_1k=2.0,
        output_cost_per_1k=8.0,
    )
    cost = LLM_COST.labels(provider="mock", role="writer")._value.get()
    assert cost == pytest.approx(6.0)


def test_sse_gauge_inc_dec():
    before = SSE_CONNECTIONS._value.get()
    SSE_CONNECTIONS.inc()
    assert SSE_CONNECTIONS._value.get() == before + 1
    SSE_CONNECTIONS.dec()
    assert SSE_CONNECTIONS._value.get() == before
