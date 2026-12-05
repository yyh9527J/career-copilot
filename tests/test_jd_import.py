"""手动导入 JD：解析、持久化、可选 API Token。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from career_copilot.jd_import import import_jd
from web.main import create_app

JD_TEXT = """公司：测试科技
岗位职责：
1. 负责 AI 应用后端开发，使用 Python、FastAPI。
2. 参与 RAG 检索链路和评测。
任职要求：
1. 熟悉 Python、SQL、Redis。
2. 本科及以上学历，每周实习 4 天。
"""


def test_import_jd_parses_and_keeps_raw_text():
    parsed = import_jd(JD_TEXT, title="AI 应用开发实习生", company="测试科技")
    assert parsed["title"] == "AI 应用开发实习生"
    assert parsed["company"] == "测试科技"
    assert parsed["source"] == "imported"
    assert "Python" in parsed["skills"]
    assert parsed["raw_text"].startswith("公司：测试科技")


def test_imported_jd_crud_and_token(settings):
    settings.app_api_token = "secret-token"
    client = TestClient(create_app(settings, llm=None))
    payload = {"text": JD_TEXT, "title": "AI 应用开发实习生", "company": "测试科技"}

    denied = client.post("/jd/import", json=payload)
    assert denied.status_code == 401
    assert "X-API-Token" in denied.json()["detail"]

    created = client.post(
        "/jd/import", json=payload, headers={"X-API-Token": "secret-token"}
    )
    assert created.status_code == 200
    jd_id = created.json()["id"]
    assert jd_id > 0

    listed = client.get("/jd/imported").json()["items"]
    assert any(item["id"] == jd_id for item in listed)
    assert listed[0]["requirements"]

    deleted = client.delete(
        f"/jd/imported/{jd_id}", headers={"X-API-Token": "secret-token"}
    )
    assert deleted.status_code == 200
    assert client.delete(
        f"/jd/imported/{jd_id}", headers={"X-API-Token": "secret-token"}
    ).status_code == 404


def test_imported_jd_can_generate_without_search(settings, profile_text):
    client = TestClient(create_app(settings, llm=None))
    created = client.post("/jd/import", json={
        "text": JD_TEXT, "title": "AI 应用开发实习生", "company": "测试科技",
    }).json()
    generated = client.post("/resume", json={
        "session_id": "00000000-0000-0000-0000-000000000123",
        "profile": profile_text,
        "jd_ids": [created["id"]],
        "mode": "targeted",
        "force": True,
    }).json()
    assert generated["stage"] == "resume_ready"
    assert len(generated["resumes"]) == 1
    assert generated["resumes"][0]["jd"]["title"] == "AI 应用开发实习生"
    assert generated["resumes"][0]["jd"]["url"].startswith("imported:")
