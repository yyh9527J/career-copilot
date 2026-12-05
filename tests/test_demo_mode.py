"""零 Key 演示模式：不配置模型也能走通搜索、生成和导出。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from web.main import create_app


def test_demo_mode_runs_without_model_key(settings):
    settings.demo_mode = True
    settings.deepseek_api_key = ""
    client = TestClient(create_app(settings, llm=None))

    health = client.get("/health").json()
    assert health["demo_mode"] is True
    assert health["model"] == "demo"

    response = client.post("/run", json={
        "description": "AI 应用开发 实习",
        "profile": "",
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["stage"] == "done"
    assert data["jobs"]
    assert data["resumes"]

    package = data["resumes"][0]
    assert package["resume"]["projects"]
    assert package["resume"]["quality"]["score"] >= 80
    assert package["resume"]["quality"]["style_score"] >= 80

    download = client.get(f"/sessions/{data['session_id']}/files/resume.pdf")
    assert download.status_code == 200
    assert download.content[:4] == b"%PDF"
