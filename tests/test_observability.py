"""可观测性测试：trace 落库、指标聚合、Web 指标端点。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from career_copilot.observability import TraceStore
from web.main import create_app


def test_trace_store_aggregates_runs_and_spans(tmp_path):
    store = TraceStore(tmp_path / "trace.db")
    run_id = store.start_run("generate_resumes", "mode=targeted")
    with store.span(run_id, "generate_resume", job_id="real-01"):
        pass
    store.finish_run(
        run_id, status="ok", output_summary="1 resume",
        tokens_in=1200, tokens_out=800, cost_usd=0.002,
    )

    metrics = store.metrics()
    assert metrics["runs"] == 1
    assert metrics["spans"] == 1
    assert metrics["success_rate"] == 1.0
    assert metrics["avg_tokens_in"] == 1200
    assert metrics["avg_tokens_out"] == 800
    assert metrics["avg_cost_usd"] == 0.002
    assert metrics["nodes"]["generate_resume"]["count"] == 1

    runs = store.recent_runs()
    assert runs[0]["kind"] == "generate_resumes"
    assert runs[0]["status"] == "ok"


def test_trace_store_records_failure(tmp_path):
    store = TraceStore(tmp_path / "trace.db")
    run_id = store.start_run("generate_resumes")
    store.finish_run(run_id, status="error", error="boom")
    metrics = store.metrics()
    assert metrics["runs"] == 1
    assert metrics["success_rate"] == 0
    assert store.recent_runs()[0]["error"] == "boom"


def test_metrics_endpoint_after_demo_run(settings):
    settings.demo_mode = True
    settings.app_api_token = "test-token"
    client = TestClient(create_app(settings, llm=None))
    headers = {"X-API-Token": "test-token"}
    run = client.post("/run", json={
        "description": "AI 应用开发实习",
        "profile": "",
    }, headers=headers)
    assert run.status_code == 200
    session_id = run.json()["session_id"]

    generated = client.post("/resume", json={
        "session_id": session_id,
        "indexes": [0],
        "profile": "",
        "mode": "targeted",
    }, headers=headers)
    assert generated.status_code == 200, generated.text

    metrics = client.get("/metrics", headers=headers)
    assert metrics.status_code == 200
    data = metrics.json()
    assert data["runs"] >= 1
    assert data["spans"] >= 1
    assert data["success_rate"] > 0
    assert "p95_ms" in data
    assert "demo_generate" in data["nodes"]
