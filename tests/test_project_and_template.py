"""项目解读、模板解析、澄清问题、简历注入的离线测试。"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from career_copilot.clarify import answers_to_text, build_questions, rule_questions
from career_copilot.project import (
    ProjectSnapshot,
    analyze_project,
    classify_source,
    fallback_profile,
    fetch_project,
    normalize_profile,
    parse_repo_url,
    project_profile_to_text,
)
from career_copilot.resume import generate_resume
from career_copilot.template import detect_sections, parse_template
from tests.fakes import FakeLLM
from web.main import create_app


def test_classify_source_all_four_kinds():
    assert classify_source("https://github.com/a/b") == "github"
    assert classify_source("https://gitee.com/a/b") == "gitee"
    assert classify_source(r"E:\my-project") == "local"
    assert classify_source("https://demo.example.com/app") == "demo"
    assert classify_source("") == "unknown"


def test_parse_repo_url():
    assert parse_repo_url("https://github.com/foo/bar") == ("foo", "bar")
    assert parse_repo_url("https://gitee.com/foo/bar.git") == ("foo", "bar")


def test_local_project_fetch_rejects_outside_scope(tmp_path):
    with pytest.raises(ValueError):
        fetch_project(str(tmp_path / "nonexistent"), settings=None)


def test_local_project_allowed_by_configured_root(tmp_path):
    from career_copilot.config import Settings

    project_dir = tmp_path / "my-app"
    project_dir.mkdir()
    (project_dir / "README.md").write_text("# demo app\nPython service\n", encoding="utf-8")
    (project_dir / "requirements.txt").write_text("flask\n", encoding="utf-8")
    settings = Settings(
        _env_file=None,
        search_workspace_root=str(tmp_path / "workspace"),
        allowed_project_roots=str(tmp_path),
    )
    snapshot = fetch_project(str(project_dir), settings=settings)
    assert snapshot.kind == "local"
    assert snapshot.name == "my-app"
    assert snapshot.readme or snapshot.manifests


def test_local_project_respects_max_file_limit(tmp_path):
    from career_copilot.config import Settings

    project_dir = tmp_path / "limited"
    project_dir.mkdir()
    for index in range(4):
        (project_dir / f"file_{index}.py").write_text("print('ok')", encoding="utf-8")
    settings = Settings(
        _env_file=None, search_workspace_root=str(tmp_path),
        allowed_project_roots=str(tmp_path), max_project_files=2,
    )
    snapshot = fetch_project(str(project_dir), settings)
    assert len(snapshot.tree) == 2


def test_demo_host_validation_allows_public_and_rejects_private(monkeypatch):
    from career_copilot import project as project_module

    monkeypatch.setattr(project_module.socket, "getaddrinfo", lambda host, *_args, **_kwargs: [
        (2, 1, 6, "", ("93.184.216.34" if host == "public.example.com" else "127.0.0.1", 443))
    ])
    project_module._check_host("https://public.example.com/demo", allow_demo=True)
    with pytest.raises(ValueError, match="非公网"):
        project_module._check_host("https://private.example.com/admin", allow_demo=True)


def test_public_demo_fetch_uses_safe_http_path(settings, monkeypatch):
    from career_copilot import project as project_module

    def fake_get(url, token="", accept="", allow_demo=False):
        assert allow_demo is True
        return "Demo 首页 项目功能"

    monkeypatch.setattr(project_module, "_http_get", fake_get)
    snapshot = fetch_project("https://demo.example.com/app", settings)
    assert snapshot.kind == "demo"
    assert "项目功能" in snapshot.demo_text


def test_local_project_rejects_unlisted_root(tmp_path):
    from career_copilot.config import Settings

    outside = tmp_path / "outside"
    outside.mkdir()
    settings = Settings(
        _env_file=None,
        search_workspace_root=str(tmp_path / "workspace"),
        allowed_project_roots=str(tmp_path / "only-this"),
    )
    with pytest.raises(ValueError, match="不在允许范围内"):
        fetch_project(str(outside), settings=settings)


def test_fetch_project_rejects_ssrf_host():
    with pytest.raises(ValueError):
        fetch_project("http://192.168.1.1/admin", settings=None)


def test_analyze_project_with_llm(settings):
    payload = {
        "name": "校园二手书平台",
        "one_liner": "面向学生的二手书交易网站",
        "tech_stack": ["React", "Spring Boot"],
        "features": ["图书检索", "订单管理"],
        "evidence": ["README.md", "package.json"],
        "metrics": ["163 项 pytest 全部 mock", "40 题评测通过 38 题（95%）"],
    }
    # 第 1 次调用：项目画像；第 2 次调用：代码工作点（深读）。给空数组使结果确定。
    llm = FakeLLM([
        "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```",
        json.dumps({"code_points": []}, ensure_ascii=False),
    ])
    snapshot = ProjectSnapshot(kind="github", name="校园二手书平台", url="https://github.com/a/b")
    profile = analyze_project(snapshot, llm)
    assert profile["name"] == "校园二手书平台"
    assert profile["tech_stack"] == ["React", "Spring Boot"]
    assert profile["metrics"] == ["163 项 pytest 全部 mock", "40 题评测通过 38 题（95%）"]
    assert "可核验数据" in project_profile_to_text(profile)
    assert profile["contribution"] == ""
    assert profile["needs_user_input"] is True
    assert profile["code_points"] == []


def test_analyze_project_extracts_code_points(settings):
    profile_payload = {
        "name": "校园二手书平台", "one_liner": "二手书交易",
        "tech_stack": ["Java"], "features": ["图书检索"],
        "evidence": [], "metrics": [],
    }
    cp_payload = {"code_points": [
        {"summary": "实现图书检索接口", "files": ["src/SearchController.java", "src/BookService.java"],
         "kind": "feature", "detail": "支持关键词分页", "evidence": "findBooks"},
        {"summary": "  ", "files": [], "kind": "feature"},  # 空 summary 应被过滤
        {"summary": "订单状态机", "files": "src/Order.java", "kind": "feature"},  # 文件名字符串转列表
    ]}
    llm = FakeLLM([
        "```json\n" + json.dumps(profile_payload, ensure_ascii=False) + "\n```",
        json.dumps(cp_payload, ensure_ascii=False),
    ])
    snapshot = ProjectSnapshot(kind="local", name="校园二手书平台", url="E:/book")
    profile = analyze_project(snapshot, llm, settings=settings)
    summaries = [c["summary"] for c in profile["code_points"]]
    assert "实现图书检索接口" in summaries
    assert "订单状态机" in summaries
    assert not any(s.strip() == "" for s in summaries)
    cp = next(c for c in profile["code_points"] if c["summary"] == "订单状态机")
    assert cp["files"] == ["src/Order.java"]


def test_analyze_project_code_points_respects_max(settings):
    from career_copilot.config import Settings

    small = Settings(_env_file=None, project_code_points_max=2)
    profile_payload = {"name": "X", "tech_stack": [], "features": [], "evidence": [], "metrics": []}
    cp_payload = {"code_points": [
        {"summary": f"点{i}", "files": [f"f{i}.py"]} for i in range(5)
    ]}
    llm = FakeLLM([
        json.dumps(profile_payload, ensure_ascii=False),
        json.dumps(cp_payload, ensure_ascii=False),
    ])
    snapshot = ProjectSnapshot(kind="local", name="X", url="E:/x")
    profile = analyze_project(snapshot, llm, settings=small)
    assert len(profile["code_points"]) == 2


def test_deep_read_can_be_disabled():
    from career_copilot.config import Settings

    settings = Settings(_env_file=None, project_deep_read=False)
    profile_payload = {"name": "X", "tech_stack": [], "features": [], "evidence": [], "metrics": []}
    # 只给 1 个响应：若深读未禁用，第 2 次调用会抛 StopIteration（被吞掉）；
    # 这里断言实际只调了 1 次，证明深读被禁用。
    llm = FakeLLM([json.dumps(profile_payload, ensure_ascii=False)])
    snapshot = ProjectSnapshot(kind="github", name="X", url="https://github.com/a/b")
    profile = analyze_project(snapshot, llm, settings=settings)
    assert len(llm.calls) == 1
    assert profile["code_points"] == []


def test_analyze_project_prefers_chinese_readable_name():
    """英文目录名不应直接进简历：优先用 README 里的中文标题。"""
    snapshot = ProjectSnapshot(
        kind="local", name="demo_project", url="E:/demo_project",
        readme="# 校园二手书平台后端\n面向在校学生的二手书交易服务",
    )
    profile = analyze_project(snapshot, llm=None)
    assert profile["name"] == "校园二手书平台后端"


def test_fallback_profile_has_empty_code_points():
    snapshot = ProjectSnapshot(
        name="demo", kind="local", url="E:/demo",
        readme="# Demo\n构建组件库，支持主题切换。\n提供文档站点。",
    )
    profile = fallback_profile(snapshot)
    assert profile["code_points"] == []


def test_fallback_profile_extracts_manifest_tech():
    snapshot = ProjectSnapshot(
        name="demo", kind="local", url="E:/demo",
        manifests={"package.json": '{"dependencies":{"react":"^18","axios":"^1"}}'},
        readme="# Demo\n构建组件库，支持主题切换。\n提供文档站点。",
    )
    profile = fallback_profile(snapshot)
    assert "React" in profile["tech_stack"] or "react" in profile["tech_stack"]
    assert profile["features"]
    assert profile["contribution"] == ""


def test_normalize_profile_clamps_and_keeps_contribution_empty():
    snapshot = ProjectSnapshot(name="x", kind="demo", url="https://x")
    profile = normalize_profile({"tech_stack": ["a"] * 30, "contribution": "我写的"}, snapshot)
    assert len(profile["tech_stack"]) == 15
    assert profile["contribution"] == ""


def test_project_profile_to_text_has_placeholder():
    text = project_profile_to_text({"name": "X", "tech_stack": ["Java"], "features": ["A"]})
    assert "待你补充" in text
    assert "Java" in text


def test_project_profile_to_text_confirmed_replaces_placeholder():
    # 用户已确认「全是我做的」后，不能再提示「待你补充」，否则模型不敢写职责
    text = project_profile_to_text(
        {"name": "X", "tech_stack": ["Java"], "code_points": [{"summary": "实现 A"}]},
        confirmed=True,
    )
    assert "待你补充" not in text
    assert "已确认" in text
    assert "实现 A" in text


def test_builtin_template_has_reference_structure():
    from career_copilot.template import (
        builtin_template_path,
        builtin_templates,
        parse_template,
    )

    presets = builtin_templates()
    assert any(item["id"] == "tech_project" for item in presets)
    path = builtin_template_path("tech_project")
    assert path is not None and path.is_file()
    profile = parse_template(path)
    for section in ("个人信息", "教育背景", "实习经历", "项目经历", "自我评价"):
        assert section in profile.sections
    assert "项目简介" in profile.field_labels or "我的职责" in profile.field_labels


def test_builtin_template_assets_exist():
    from career_copilot.template import builtin_template_asset

    for template_id in ("tech_project", "general"):
        assert builtin_template_asset(template_id, "sample") is not None
        assert builtin_template_asset(template_id, "thumbnail") is not None


def test_templates_endpoint_exposes_preview_and_file(settings):
    client = TestClient(create_app(settings, llm=None))
    items = client.get("/templates").json()["templates"]
    tech = next(item for item in items if item["id"] == "tech_project")
    assert tech["preview_url"].endswith("/preview")
    assert tech["file_url"].endswith("/file")

    preview = client.get(tech["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/")

    pdf = client.get(tech["file_url"])
    assert pdf.status_code == 200
    assert "application/pdf" in pdf.headers["content-type"]


def test_templates_endpoint_lists_builtin(settings):
    client = TestClient(create_app(settings, llm=None))
    data = client.get("/templates").json()
    assert data["templates"][0]["id"] == "tech_project"
    assert data["templates"][0]["name"]


def test_service_loads_builtin_template(settings):
    from career_copilot.service import CareerService

    service = CareerService(settings, llm=None)
    template = service.load_template("", "tech_project")
    assert template["id"] == "tech_project"
    assert "实习经历" in template["sections"]


def test_template_store_roundtrip(tmp_path):
    from career_copilot.template_store import (
        list_user_templates,
        register_user_template,
        resolve_user_template,
    )

    base = tmp_path / "templates"
    base.mkdir()
    saved = base / "my.docx"
    saved.write_bytes(b"fake")
    entry = register_user_template(base, saved, "我的模板.docx")

    assert entry["id"].startswith("tpl_")
    assert resolve_user_template(base, entry["id"]) == saved.resolve()
    listed = list_user_templates(base)
    assert listed[0]["name"] == "我的模板.docx"
    assert listed[0]["kind"] == "custom"


def test_service_loads_custom_template(settings):
    from career_copilot.service import CareerService
    from career_copilot.template_store import register_user_template, store_dir

    base = store_dir(settings)
    saved = base / "custom.txt"
    saved.write_text("教育背景\n项目经历\n专业技能", encoding="utf-8")
    entry = register_user_template(base, saved, "自定义模板")

    service = CareerService(settings, llm=None)
    template = service.load_template("", entry["id"])
    assert template["id"] == entry["id"]
    assert "教育背景" in template["sections"]


def test_uploaded_template_survives_app_restart(settings):
    """上传的模板写入 data/templates + registry，重启后仍应可选。"""
    first = TestClient(create_app(settings, llm=None))
    uploaded = first.post(
        "/upload-template",
        files={"file": ("kept.txt", "教育背景\n项目经历".encode("utf-8"), "text/plain")},
    ).json()
    assert uploaded["id"]

    # 新 app 实例等价于重启：内存会话清空，但磁盘模板库保留
    second = TestClient(create_app(settings, llm=None))
    items = second.get("/templates").json()["templates"]
    assert any(item["id"] == uploaded["id"] for item in items)


def test_delete_custom_template_removes_entry_and_file(settings):
    from career_copilot.template_store import register_user_template, store_dir

    base = store_dir(settings)
    saved = base / "to-delete.txt"
    saved.write_text("教育背景\n项目经历", encoding="utf-8")
    entry = register_user_template(base, saved, "待删除模板")

    client = TestClient(create_app(settings, llm=None))
    response = client.delete(f"/templates/{entry['id']}")
    assert response.status_code == 200
    assert not saved.exists()
    listed = client.get("/templates").json()["templates"]
    assert all(item["id"] != entry["id"] for item in listed)


def test_delete_builtin_template_is_rejected(settings):
    client = TestClient(create_app(settings, llm=None))
    assert client.delete("/templates/tech_project").status_code == 400


def test_upload_template_registers_in_library(settings):
    client = TestClient(create_app(settings, llm=None))
    response = client.post(
        "/upload-template",
        files={"file": ("tpl.txt", "姓名：\n教育背景\n项目经历".encode("utf-8"), "text/plain")},
    )
    data = response.json()
    assert data["id"].startswith("tpl_")

    listed = client.get("/templates").json()["templates"]
    assert any(item["id"] == data["id"] and item["kind"] == "custom" for item in listed)


def test_detect_sections():
    text = "张三\n# 教育背景\n某大学\n## 项目经历\nX 项目\n专业技能\nJava"
    sections = detect_sections(text)
    assert "教育背景" in sections
    assert "项目经历" in sections


def test_parse_template_plain_text(tmp_path, settings):
    template = tmp_path / "resume.txt"
    template.write_text(
        "姓名：\n电话：\n邮箱：\n\n教育背景\n学校 专业 时间\n\n项目经历\n项目名称 项目角色 技术栈 主要工作 成果\n",
        encoding="utf-8",
    )
    profile = parse_template(template, settings)
    assert "教育背景" in profile.sections
    assert "姓名" in profile.field_labels
    assert "项目角色" in profile.field_labels
    assert profile.style_notes


def test_parse_template_image_without_ocr_degrades(tmp_path, settings):
    image = tmp_path / "tpl.png"
    image.write_bytes(b"fake image bytes")
    profile = parse_template(image, settings)
    assert profile.warnings or "图片模板" in "；".join(profile.style_notes)


def test_rule_questions_asks_personal_and_contribution():
    # 项目代码不能证明个人贡献，必须与其他客观身份信息一起追问。
    projects = [{"name": "项目A", "tech_stack": ["Java"], "features": [], "contribution": ""}]
    questions = rule_questions("我会 Java", ["姓名", "邮箱", "项目角色"], projects)
    fields = [q["field"] for q in questions]
    assert "姓名" in fields
    assert "邮箱" in fields
    assert "contribution_1" in fields


def test_rule_questions_skips_answered():
    projects = [{"name": "项目A", "contribution": ""}]
    questions = rule_questions("姓名：张三 邮箱：a@b.com", ["姓名", "邮箱"], projects,
                               answers={"contribution_1": "我负责后端"})
    fields = [q["field"] for q in questions]
    assert "姓名" not in fields
    assert "contribution_1" not in fields


def test_llm_questions_with_fake(settings):
    payload = {"questions": [
        {"id": "q1", "field": "contribution_1", "question": "你负责什么？",
         "reason": "代码无法证明作者", "suggested_answer": ""}
    ]}
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    questions = build_questions("背景", {}, [{"name": "X"}], [], "", llm, settings=settings)
    assert len(questions) == 1
    assert questions[0]["field"] == "contribution_1"


def test_attribution_skips_rule_contribution_question(settings):
    # 内容确认弹窗点了「全是我做的」的项目，不再重复追问个人贡献
    projects = [{"name": "项目A", "contribution": ""}]
    attribution = {"projects": [{"name": "项目A", "all_mine": True, "description": ""}]}
    questions = build_questions("背景", {}, projects, [], "", None,
                                settings=settings, attribution=attribution)
    assert all(q["field"] != "contribution_1" for q in questions)


def test_attribution_covers_llm_contribution_question(settings):
    payload = {"questions": [
        {"id": "q1", "field": "", "question": "在 项目A 中，你本人具体负责了哪些模块或任务？",
         "reason": "代码无法证明作者"},
        {"id": "q2", "field": "", "question": "项目B 有没有可量化的成果？例如测试覆盖率。",
         "reason": "数字不能编造"},
    ]}
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    projects = [{"name": "项目A", "contribution": ""}, {"name": "项目B", "contribution": ""}]
    attribution = {"projects": [{"project_index": 0, "name": "项目A", "all_mine": True}]}
    questions = build_questions("背景", {}, projects, [], "", llm,
                                settings=settings, attribution=attribution)
    texts = [q["question"] for q in questions]
    assert not any("项目A" in text for text in texts)
    assert any("项目B" in text for text in texts)


def test_attribution_by_index_covers_project_question(settings):
    # 前端只传 project_index、名称与画像不完全一致时，也要按序号认出已确认项目
    projects = [{"name": "项目A（清洗后的名字）", "contribution": ""}]
    attribution = {"projects": [{"project_index": 0, "all_mine": True}]}
    questions = build_questions("背景", {}, projects, [], "", None,
                                settings=settings, attribution=attribution)
    assert all(q["field"] != "contribution_1" for q in questions)
    assert all("项目A" not in q["question"] for q in questions)


def test_duplicate_contribution_questions_keep_one(settings):
    payload = {"questions": [
        {"id": "q1", "field": "", "question": "在 项目A 中，你具体负责了哪些模块？"},
    ]}
    projects = [{"name": "项目A", "contribution": ""}]
    questions = build_questions("背景", {}, projects, [], "",
                                FakeLLM([json.dumps(payload, ensure_ascii=False)]),
                                settings=settings)
    contributions = [q for q in questions
                     if "项目A" in q["question"] and "负责" in q["question"]]
    assert len(contributions) == 1


def test_all_projects_covered_drops_generic_contribution_question(settings):
    payload = {"questions": [
        {"id": "q1", "field": "", "question": "你在项目中负责了哪些模块或具体工作？"},
    ]}
    projects = [{"name": "项目A"}, {"name": "项目B"}]
    attribution = {"projects": [
        {"name": "项目A", "all_mine": True},
        {"name": "项目B", "all_mine": True},
    ]}
    questions = build_questions("背景", {}, projects, [], "",
                                FakeLLM([json.dumps(payload, ensure_ascii=False)]),
                                settings=settings, attribution=attribution)
    assert not any("负责" in q["question"] for q in questions)


def test_multiple_llm_questions_without_field_are_kept(settings):
    # LLM 常见输出 field 为空；不能因为按 field 去重就只剩第一条
    payload = {"questions": [
        {"id": "q1", "field": "", "question": "你的求职意向岗位是什么？"},
        {"id": "q2", "field": "", "question": "你期望的工作城市是哪里？"},
    ]}
    questions = build_questions("背景", {}, [], [], "",
                                FakeLLM([json.dumps(payload, ensure_ascii=False)]),
                                settings=settings)
    assert len(questions) == 2


def test_all_projects_covered_drops_project_experience_request(settings):
    payload = {"questions": [
        {"id": "q1", "field": "",
         "question": "你是否有 Java 项目开发经历？请提供项目名称、项目时间、项目简介，以及个人负责的模块和成果。"},
    ]}
    projects = [{"name": "项目A"}, {"name": "项目B"}]
    attribution = {"projects": [
        {"name": "项目A", "all_mine": True},
        {"name": "项目B", "all_mine": True},
    ]}
    questions = build_questions("背景", {}, projects, [], "",
                                FakeLLM([json.dumps(payload, ensure_ascii=False)]),
                                settings=settings, attribution=attribution)
    assert questions == []


def test_metric_question_survives_attribution(settings):
    # 归属确认只免掉「你做了什么」，量化数字仍要用户提供
    payload = {"questions": [
        {"id": "q1", "field": "", "question": "项目A 的接口 QPS 从多少提升到多少？"},
    ]}
    projects = [{"name": "项目A"}]
    attribution = {"projects": [{"name": "项目A", "all_mine": True}]}
    questions = build_questions("背景", {}, projects, [], "",
                                FakeLLM([json.dumps(payload, ensure_ascii=False)]),
                                settings=settings, attribution=attribution)
    assert any("QPS" in q["question"] for q in questions)


def test_selected_experience_candidates_skip_question(settings):
    payload = {"questions": [
        {"id": "q1", "field": "", "question": "你是否有实习或工作经历？如果有请提供公司、职位和时间。",
         "reason": "客观个人事实"},
    ]}
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    attribution = {"projects": [], "experiences": [
        {"exp_index": 0, "company": "某公司",
         "selected": ["实现订单接口开发与联调"], "description": ""},
    ]}
    assert build_questions("背景", {}, [], [], "", llm,
                           settings=settings, attribution=attribution) == []


def test_confirmed_experience_skips_internship_question(settings):
    payload = {"questions": [
        {"id": "q1", "field": "", "question": "你是否有实习或工作经历？如果有请提供公司、职位和时间。",
         "reason": "客观个人事实"},
    ]}
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    # 弹窗里描述过经历
    attribution = {"projects": [], "experiences": [
        {"exp_index": 0, "company": "某公司", "description": "我做了接口联调"}]}
    assert build_questions("背景", {}, [], [], "", llm,
                           settings=settings, attribution=attribution) == []
    # 表单里填全了经历（姓名/电话等必填项缺失仍会追问，属于另一类问题）
    profile_fields = {"experience": [
        {"company": "某公司", "role": "后端实习生", "period": "2024.07-2024.09"}]}
    questions = build_questions("背景", {}, [], [], "", llm, settings=settings,
                                profile_fields=profile_fields)
    assert not any("实习" in q["question"] or "工作经历" in q["question"]
                   for q in questions)
    assert any(q["field"] == "name" for q in questions)


def test_answers_to_text():
    text = answers_to_text({"姓名": "张三", "contribution_1": "负责后端"})
    assert "张三" in text and "负责后端" in text


def test_generate_resume_injects_projects_and_answers(settings):
    captured = {}

    class CaptureLLM:
        def invoke(self, messages):
            captured["prompt"] = messages[0].content
            return json.dumps({
                "summary": "概述", "skills": ["Java"], "experience": [],
                "projects": [{"name": "P", "tech": ["Java"], "bullets": ["实现检索"]}],
                "education": [], "suggestions": [],
            }, ensure_ascii=False)

    generate_resume(
        "我会 Java", {"title": "后端"}, {}, CaptureLLM(),
        project_profiles=[{"name": "P", "tech_stack": ["Java"], "features": ["检索"]}],
        template_context="章节顺序：教育背景 → 项目经历",
        answers={"contribution_1": "我负责后端"},
    )
    prompt = captured["prompt"]
    assert "P" in prompt
    assert "我负责后端" in prompt
    assert "教育背景 → 项目经历" in prompt
    assert "待你补充" in prompt or "本人确认" in prompt


def test_upload_template_endpoint(settings):
    app = create_app(settings, llm=None)
    client = TestClient(app)
    response = client.post(
        "/upload-template",
        files={"file": ("tpl.txt", "姓名：\n教育背景\n项目经历".encode("utf-8"), "text/plain")},
    )
    assert response.status_code == 200
    data = response.json()
    assert "教育背景" in data["sections"]
    assert data["path"].startswith("data/templates/")


def test_upload_template_rejects_bad_extension(settings):
    client = TestClient(create_app(settings, llm=None))
    response = client.post("/upload-template", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert response.status_code == 400
    legacy = client.post("/upload-template", files={"file": ("old.doc", b"legacy", "application/msword")})
    assert legacy.status_code == 400


def test_analyze_project_endpoint_rejects_ssrf(settings):
    client = TestClient(create_app(settings, llm=None))
    response = client.post("/analyze-project", json={"url": "http://127.0.0.1/admin"})
    assert response.status_code == 400


def test_run_with_project_and_template(settings, monkeypatch, profile_text, tmp_path):
    monkeypatch.setattr("career_copilot.service.fetch_project", lambda *a, **k: ProjectSnapshot(
        kind="local", name="本地项目", url="E:/x", description="一个项目",
        manifests={"package.json": '{"dependencies":{"react":"^18"}}'},
    ))
    monkeypatch.setattr("career_copilot.jd.fetch_jd_text",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("offline")))

    template = tmp_path / "tpl.txt"
    template.write_text("姓名：\n教育背景\n项目经历", encoding="utf-8")
    client = TestClient(create_app(settings, llm=None))
    data = client.post("/run", json={
        "description": "Java 后端校招",
        "profile": profile_text,
        "project_urls": [r"E:\my-project"],
        "template_path": str(template),
        "answers": {"contribution_1": "我负责后端开发"},
    }).json()
    assert data["stage"] == "done"
    assert len(data["projects"]) == 1
    assert data["projects"][0]["name"] == "本地项目"
    assert data["template"] is not None
