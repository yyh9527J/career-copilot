"""零 Key 演示模式：不配置模型也能走通搜索、生成和导出。"""

from __future__ import annotations

import io

import pdfplumber
import pytest
from fastapi.testclient import TestClient

from career_copilot import exporters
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


def test_demo_mode_filled_profile_still_uses_demo_persona(settings):
    """填了表单也不能把演示候选人覆盖成缺“技能”行的文本，否则全部掉到 9 分。"""
    settings.demo_mode = True
    settings.deepseek_api_key = ""
    client = TestClient(create_app(settings, llm=None))

    response = client.post("/run", json={
        "description": "AI 应用开发 实习",
        "profile": "",
        "profile_fields": {
            "name": "张三",
            "phone": "13800000000",
            "email": "zhang@example.com",
            "intended_role": "AI 应用开发实习生",
            "education": [{
                "school": "某大学", "degree": "本科",
                "major": "计算机科学与技术", "period": "2023.09-2027.06",
            }],
            "experience": [{
                "company": "某公司", "role": "后端实习生",
                "period": "2025.06-2025.12", "description": "参与接口开发",
            }],
        },
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["stage"] == "done"
    assert data["resumes"][0]["name"] == "张三"
    scores = [package["match"]["score"] for package in data["resumes"]]
    assert scores and min(scores) >= 60
    assert all(package["match"].get("label") != "不建议" for package in data["resumes"])

    download = client.get(f"/sessions/{data['session_id']}/files/resume.pdf")
    assert download.status_code == 200
    with pdfplumber.open(io.BytesIO(download.content)) as pdf:
        text = pdf.pages[0].extract_text() or ""
    assert "张三" in text
    assert "13800000000" in text


def test_demo_mode_pdf_embeds_chinese_font(settings):
    """PDF 必须嵌入中文字体，不能退回 Helvetica 变成方框/乱码。"""
    settings.demo_mode = True
    settings.deepseek_api_key = ""
    client = TestClient(create_app(settings, llm=None))

    data = client.post("/run", json={
        "description": "AI 应用开发 实习", "profile": "",
    }).json()
    download = client.get(f"/sessions/{data['session_id']}/files/resume.pdf")
    assert download.status_code == 200
    assert download.content[:4] == b"%PDF"
    assert len(download.content) > 20_000

    with pdfplumber.open(io.BytesIO(download.content)) as pdf:
        page = pdf.pages[0]
        text = page.extract_text() or ""
        fonts = {char["fontname"] for char in page.chars}
    assert "技能" in text or "项目" in text
    assert any("NotoSansSC" in font for font in fonts)


def test_demo_mode_disables_admin_endpoints(settings):
    """公网演示模式不需要 token 也不能改配置、删会话或读运行指标。"""
    settings.demo_mode = True
    settings.deepseek_api_key = ""
    client = TestClient(create_app(settings, llm=None))

    assert client.post("/settings", json={}).status_code == 403
    assert client.get("/metrics").status_code == 403
    assert client.get("/analytics/funnel").status_code == 403

    assert client.get("/settings").status_code == 200
    home = client.get("/")
    assert home.status_code == 200
    assert home.headers["x-content-type-options"] == "nosniff"
    assert home.headers["x-frame-options"] == "DENY"


def test_pdf_export_fails_loudly_without_cjk_font(monkeypatch, tmp_path):
    """没有中文字体时必须报错，不能静默导出 Helvetica 乱码 PDF。"""
    monkeypatch.setattr(exporters, "_find_cjk_font", lambda: None)
    with pytest.raises(RuntimeError, match="未找到中文 PDF 字体"):
        exporters._write_resume_pdf(tmp_path / "resume.pdf", {}, {})
