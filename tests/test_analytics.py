from fastapi.testclient import TestClient

from career_copilot.analytics import FunnelStore
from web.main import create_app


def test_funnel_summary_and_conversion(tmp_path):
    store = FunnelStore(tmp_path / "funnel.db")
    assert store.summary()["empty"] is True

    store.record("search", "s1")
    store.record("search", "s2")
    store.record("resume", "s1")
    store.record("download", "s1")
    store.record("applied", "s1")

    summary = store.summary()
    assert summary["events"] == {
        "search": 2, "resume": 1, "download": 1, "applied": 1
    }
    assert summary["unique_sessions"] == 2
    assert summary["conversion"] == {
        "search_to_resume": 0.5,
        "resume_to_download": 1.0,
        "resume_to_applied": 1.0,
    }
    assert len(store.recent()) == 5


def test_funnel_endpoint_is_local_and_private(tmp_path, settings):
    app = create_app(settings, llm=None)
    app.state.funnel.record("search", "session-1")
    body = TestClient(app).get("/analytics/funnel").json()
    assert body["summary"]["events"]["search"] == 1
    assert "query" not in body["summary"]


def test_client_event_endpoint_whitelists_and_counts_by_session(settings):
    app = create_app(settings, llm=None)
    client = TestClient(app)
    payload = {"event": "job_viewed", "session_id": "s1", "meta": {"job_id": "j1"}}
    assert client.post("/analytics/event", json=payload).status_code == 200
    assert client.post("/analytics/event", json=payload).status_code == 200
    assert client.post(
        "/analytics/event",
        json={"event": "download", "session_id": "s1", "meta": {}},
    ).status_code == 400
    summary = client.get("/analytics/funnel").json()["summary"]
    assert summary["funnel"]["job_viewed"] == 1
    assert summary["events"]["search"] == 0


def test_failed_search_is_not_counted_as_success(settings):
    app = create_app(settings, llm=None)
    client = TestClient(app)
    response = client.post("/search", json={})
    assert response.json()["stage"] == "error"
    summary = client.get("/analytics/funnel").json()["summary"]
    assert summary["events"]["search"] == 0
    assert summary["empty"] is True
