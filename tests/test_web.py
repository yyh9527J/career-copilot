"""Web 层测试：会话隔离、下载白名单、完整 /run 链路。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from tests.fakes import FakeLLM
from web.main import create_app


def test_health(settings):
    client = TestClient(create_app(settings, llm=None))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_resume_stream_emits_start_and_done(settings):
    settings.demo_mode = True
    client = TestClient(create_app(settings, llm=None))
    run = client.post("/run", json={"description": "AI 应用开发实习", "profile": ""})
    session_id = run.json()["session_id"]
    response = client.post("/resume/stream", json={
        "session_id": session_id,
        "indexes": [0],
        "profile": "",
        "mode": "targeted",
    })
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    body = response.text
    assert "event: start" in body
    assert "event: done" in body
    assert "resume_ready" in body


def test_run_and_download(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    client = TestClient(create_app(settings, llm=None))
    response = client.post("/run", json={
        "description": "广州 Java 后端校招",
        "profile": profile_text,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["stage"] == "done"
    assert data["jobs"]
    assert data["query"]

    session_id = data["session_id"]
    download = client.get(f"/sessions/{session_id}/files/resume.md")
    assert download.status_code == 200
    assert "text/markdown" in download.headers["content-type"]


def test_download_rejects_unknown_file(settings):
    client = TestClient(create_app(settings, llm=None))
    response = client.get("/sessions/00000000-0000-0000-0000-000000000000/files/secrets.env")
    assert response.status_code == 404


def test_delete_session_cleans_output_dir(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    app = create_app(settings, llm=None)
    client = TestClient(app)
    data = client.post("/run", json={
        "description": "Java 后端", "profile": profile_text
    }).json()
    session_id = data["session_id"]
    runtime = app.state.sessions.get(session_id)
    assert runtime is not None
    output_dir = runtime.output_dir
    assert output_dir.is_dir()
    assert client.delete(f"/sessions/{session_id}").json()["deleted"] is True
    assert not output_dir.exists()


def test_session_ttl_purges_expired(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    settings.session_ttl_seconds = 60
    app = create_app(settings, llm=None)
    client = TestClient(app)
    data = client.post("/run", json={
        "description": "Java 后端", "profile": profile_text
    }).json()
    session_id = data["session_id"]
    runtime = app.state.sessions.get(session_id)
    assert runtime is not None
    output_dir = runtime.output_dir
    # 模拟空闲超时
    runtime.last_access -= 120
    assert app.state.sessions.purge_expired() == 1
    assert app.state.sessions.get(session_id) is None
    assert not output_dir.exists()


def test_settings_expose_provider_options_without_secrets(settings):
    import json

    client = TestClient(create_app(settings, llm=None))
    response = client.get("/settings")
    data = response.json()
    assert {item["id"] for item in data["llm_providers"]} >= {
        "deepseek", "openai", "qwen", "zhipu", "custom"
    }
    assert {item["id"] for item in data["search_providers"]} >= {
        "bocha", "tavily", "serper", "demo"
    }
    assert "test-key" not in json.dumps(data, ensure_ascii=False)


def test_keywords_uses_runtime_injected_llm(settings):
    from tests.fakes import FakeLLM

    llm = FakeLLM(['{"query":"上海 Python 实习","category":"jobs","limit":5}'])
    app = create_app(settings, llm=llm)
    data = TestClient(app).post("/keywords", json={"description": "我想找上海 Python 实习"}).json()
    assert data["keywords"] == "上海 Python 实习"
    assert app.state.sessions.get(data["session_id"]).service.llm is llm


def test_saving_settings_reconfigures_existing_session(settings, monkeypatch):
    from career_copilot.config import Settings

    app = create_app(settings, llm=None)
    client = TestClient(app)
    prepared = client.post("/keywords", json={"description": "Java 后端"}).json()
    runtime = app.state.sessions.get(prepared["session_id"])
    old_graph = runtime.graph
    updated = Settings(
        _env_file=None, search_workspace_root=str(settings.root_path),
        search_source="demo", llm_provider="custom", custom_api_key="new-secret",
        custom_model="custom-model", custom_base_url="https://llm.example.com/v1",
    )
    monkeypatch.setattr("web.main.update_env_file", lambda *args, **kwargs: None)
    monkeypatch.setattr("web.main.load_settings", lambda: updated)
    response = client.post("/settings", json={
        "LLM_PROVIDER": "custom", "CUSTOM_MODEL": "custom-model",
        "CUSTOM_BASE_URL": "https://llm.example.com/v1",
    })
    assert response.status_code == 200
    assert runtime.service.settings is updated
    assert runtime.graph is not old_graph
    assert "无需重启" in response.json()["note"]


def test_run_exports_contact_and_exposes_warnings(settings, monkeypatch):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    app = create_app(settings, llm=None)
    client = TestClient(app)
    response = client.post("/run", json={
        "description": "Java 后端", "keywords": "Java 后端",
        "project_urls": ["not-a-project"],
        "profile_fields": {
            "name": "张三", "phone": "13800138000", "email": "zhang@example.com",
            "education": [{"school": "某大学", "degree": "本科", "major": "计算机"}],
        },
    })
    data = response.json()
    assert data["stage"] == "done"
    assert data["resumes"][0]["name"] == "张三"
    assert data["resumes"][0]["contact"]["phone"] == "13800138000"
    assert any("项目解析失败" in warning for warning in data["warnings"])
    assert any("模型服务不可用" in warning for warning in data["warnings"])
    download = client.get(f"/sessions/{data['session_id']}/files/resume.md")
    assert "电话：13800138000" in download.text
    assert "邮箱：zhang@example.com" in download.text


def test_health_reports_session_ttl(settings):
    settings.session_ttl_seconds = 1800
    client = TestClient(create_app(settings, llm=None))
    data = client.get("/health").json()
    assert data["session_ttl_seconds"] == 1800


def test_feedback_endpoint_persists_status(settings):
    from career_copilot.storage import SearchRepository

    client = TestClient(create_app(settings, llm=None))
    response = client.post("/jobs/feedback", json={
        "external_id": "abc123", "status": "applied",
        "url": "https://example.com/job/1", "title": "后端开发",
        "company": "某公司",
    })
    assert response.status_code == 200
    stored = SearchRepository(settings.db_path).feedback_map(["abc123"])
    assert stored["abc123"]["status"] == "applied"
    listed = client.get("/jobs/feedback").json()["items"]
    assert any(item["external_id"] == "abc123" for item in listed)
    assert listed[0]["title"] == "后端开发"

    client.post("/jobs/feedback", json={
        "external_id": "skip123", "status": "skipped",
        "url": "https://example.com/job/2", "title": "前端开发",
    })
    listed = client.get("/jobs/feedback").json()["items"]
    assert {item["status"] for item in listed} >= {"applied", "skipped"}

    cleared = client.post("/jobs/feedback", json={"external_id": "abc123", "status": ""})
    assert cleared.status_code == 200
    assert not SearchRepository(settings.db_path).feedback_map(["abc123"])


def test_feedback_endpoint_rejects_unknown_status(settings):
    client = TestClient(create_app(settings, llm=None))
    response = client.post("/jobs/feedback", json={
        "external_id": "abc123", "status": "unknown",
    })
    assert response.status_code == 400


def test_feedback_is_isolated_by_candidate(settings):
    client = TestClient(create_app(settings, llm=None))
    for candidate, status in (("candidate-a", "applied"), ("candidate-b", "skipped")):
        response = client.post("/jobs/feedback", json={
            "external_id": "same-job", "status": status,
            "title": "同名岗位", "company": "某公司",
            "candidate_id": candidate,
        })
        assert response.status_code == 200

    def statuses(candidate):
        items = client.get("/jobs/feedback", params={
            "candidate_id": candidate,
        }).json()["items"]
        return {item["external_id"]: item["status"] for item in items}

    assert statuses("candidate-a") == {"same-job": "applied"}
    assert statuses("candidate-b") == {"same-job": "skipped"}
    assert statuses("candidate-c") == {}

    client.post("/jobs/feedback", json={
        "external_id": "same-job", "status": "", "candidate_id": "candidate-a",
    })
    assert statuses("candidate-a") == {}
    assert statuses("candidate-b") == {"same-job": "skipped"}


def test_company_logo_asset_endpoint(settings):
    client = TestClient(create_app(settings, llm=None))
    response = client.get("/company-logos/bytedance.png")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/")


def test_prepare_endpoint_returns_experience_candidates(settings, profile_text):
    payload = {"items": [
        {"text": "实现订单接口开发与联调", "possibility": "high", "reason": "JD 要求"},
    ]}
    client = TestClient(create_app(
        settings, llm=FakeLLM([json.dumps(payload, ensure_ascii=False)])
    ))
    searched = client.post("/search", json={
        "description": "Java 后端", "keywords": "Java 后端",
        "profile": profile_text, "search_limit": 2,
    }).json()
    prepared = client.post("/prepare", json={
        "session_id": searched["session_id"],
        "profile_fields": {"experience": [{
            "company": "字节跳动", "role": "后端开发实习生",
            "period": "2025.07-2025.09",
        }]},
        "indexes": [1],
    }).json()
    assert prepared["experiences"][0]["candidates"][0]["text"] == "实现订单接口开发与联调"


def test_resume_download_returns_submit_ready_pdf_and_docx(settings, profile_text):
    client = TestClient(create_app(settings, llm=None))
    searched = client.post("/search", json={
        "description": "Java 后端", "keywords": "Java 后端",
        "profile": profile_text, "search_limit": 2,
    }).json()
    generated = client.post("/resume", json={
        "session_id": searched["session_id"],
        "profile_fields": {"name": "张三", "phone": "13800138000"},
        "indexes": [1], "mode": "targeted",
    }).json()
    assert generated["stage"] == "resume_ready"

    pdf = client.get(f"/sessions/{searched['session_id']}/files/resume.pdf")
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF")
    assert "application/pdf" in pdf.headers["content-type"]
    assert "filename*=" in pdf.headers["content-disposition"]

    docx = client.get(f"/sessions/{searched['session_id']}/files/resume.docx")
    assert docx.status_code == 200
    assert docx.content.startswith(b"PK")
    assert "wordprocessingml" in docx.headers["content-type"]


def test_search_then_generate_only_selected(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    client = TestClient(create_app(settings, llm=None))
    searched = client.post("/search", json={
        "description": "Java 后端", "keywords": "Java 后端",
        "profile": profile_text, "search_limit": 3,
    }).json()
    assert searched["stage"] == "searched"
    assert searched["resumes"] == []
    assert searched["job_cards"]
    assert all("match_verdict_label" in card for card in searched["job_cards"])

    generated = client.post("/resume", json={
        "session_id": searched["session_id"], "profile": profile_text,
        "indexes": [1], "mode": "targeted", "template_id": "tech_project",
    }).json()
    assert generated["stage"] == "resume_ready"
    assert len(generated["resumes"]) == 1
    assert generated["resumes"][0]["kind"] == "targeted"
    assert "实习经历" in generated["template"]["sections"]
