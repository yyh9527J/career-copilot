"""服务层与流水线测试：全程离线，不访问真实网络。"""

from __future__ import annotations

import json

import pytest

from career_copilot.graph import build_graph, run_pipeline
from career_copilot.service import CareerService
from tests.fakes import FakeLLM


def test_service_search_uses_demo_and_ranks(settings):
    service = CareerService(settings)
    rows, mode = service.search({"query": "Java 后端", "category": "jobs", "limit": 3})
    assert len(rows) <= 3
    assert "demo" in mode
    assert service.last_query == "Java 后端"


def test_service_rejects_empty_query(settings):
    with pytest.raises(ValueError):
        CareerService(settings).search({"query": ""})


def test_service_analyze_jds_falls_back_to_snippet(settings, monkeypatch):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings)
    service.search({"query": "Java 后端", "limit": 2, "category": "jobs"})
    jds = service.analyze_jds()
    assert jds
    assert all("title" in jd for jd in jds)


def test_service_build_resumes_and_export(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings, output_dir="exports/sessions/test")
    service.search({"query": "Java 后端", "limit": 2, "category": "jobs"})
    packages = service.build_resumes(profile_text)
    assert len(packages) == 2
    assert packages[0]["match"]["score"] >= 0
    files = service.export_all()
    assert "resume_md" in files and "resume_docx" in files and "resume_pdf" in files
    assert "report_csv" in files
    assert service.files()


def test_pipeline_end_to_end_without_llm(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings, output_dir="exports/sessions/pipeline")
    graph = build_graph(settings, service, llm=None)
    state = run_pipeline(graph, "广州 Java 后端校招", profile_text)
    assert state["stage"] == "done"
    assert state["request"]["query"]
    assert state["jobs"]
    assert state["jds"]
    assert state["packages"]
    assert state["files"]


def test_pipeline_with_fake_llm_generates_resume(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    resume_payload = {
        "summary": "Java 后端开发，具备校园项目经验",
        "skills": ["Java", "SQL"],
        "experience": [],
        "projects": [{"name": "校园二手书平台", "bullets": ["实现图书检索与订单管理"]}],
        "education": [{"school": "某大学", "degree": "本科", "major": "计算机"}],
        "suggestions": ["补充 Redis 实战经验"],
    }
    jd_payload = {"title": "Java 后端", "skills": ["Java", "Redis"],
                  "responsibilities": ["后端开发"]}
    highlights_payload = {"highlights": [{
        "scope": "项目：校园二手书平台",
        "text": "实现图书检索接口，支撑 200 名同学使用",
        "why": "命中 JD 后端开发要求，是项目核心工作",
        "grounding": "用户背景提到负责图书检索",
        "confidence": "high", "needs_verify": False, "relevance": 0.9,
    }]}
    llm = FakeLLM([
        json.dumps({"query": "广州 Java 后端 校招", "category": "jobs", "limit": 2}),
        json.dumps(jd_payload),       # JD 解析（岗位 1）
        json.dumps(jd_payload),       # JD 解析（岗位 2）
        json.dumps(highlights_payload),  # 亮点挖掘（新增环节）
        json.dumps(resume_payload, ensure_ascii=False),  # 简历生成（岗位 1）
        json.dumps(resume_payload, ensure_ascii=False),  # 简历生成（岗位 2）
    ])
    service = CareerService(settings, llm=llm, output_dir="exports/sessions/fake")
    graph = build_graph(settings, service, llm)
    state = run_pipeline(graph, "找 Java 后端", profile_text)
    assert state["stage"] == "done"
    assert any(p["resume"]["summary"] for p in state["packages"])
    # 亮点挖掘环节产出建议，进入 state 供前端展示
    assert state["proposed_highlights"]
    assert state["proposed_highlights"][0]["text"] == highlights_payload["highlights"][0]["text"]


def test_search_only_does_not_generate_resumes(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings)
    rows = service.search_only(
        {"query": "Java 后端", "limit": 3, "category": "jobs"}, profile_text
    )
    assert len(rows) == 3
    assert service.last_resumes == []
    assert len(service.last_matches) == 3
    assert all("verdict" in item and "reasons" in item for item in service.last_matches)


def test_generate_targeted_only_selected_job(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings, output_dir="exports/sessions/selected")
    service.search_only(
        {"query": "Java 后端", "limit": 3, "category": "jobs"}, profile_text
    )
    packages = service.generate_resumes(profile_text, indexes=[2])
    assert len(packages) == 1
    assert packages[0]["kind"] == "targeted"
    assert packages[0]["jd"]["url"] == service.last_results[1]["url"]


def test_generate_family_base_resume(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings, output_dir="exports/sessions/base")
    service.search_only(
        {"query": "Java 后端", "limit": 3, "category": "jobs"}, profile_text
    )
    packages = service.generate_resumes(
        profile_text, indexes=[1, 2, 3], mode="base"
    )
    assert len(packages) == 1
    assert packages[0]["kind"] == "base"
    assert packages[0]["jd"]["family"]["jobs"] == 3
    assert service.last_generation_kind == "base"


def test_generate_resumes_passes_attribution_to_generator(settings, monkeypatch,
                                                          profile_text):
    """选定岗位生成时，用户确认的归属必须传到简历生成器。"""
    import career_copilot.service as service_module

    calls: list[dict] = []

    def fake_generate(*_args, **kwargs):
        calls.append(kwargs)
        return {"warnings": [], "projects": []}

    monkeypatch.setattr(service_module, "generate_resume", fake_generate)
    service = CareerService(settings, llm=None,
                            output_dir="exports/sessions/test-attribution")
    service.search({"query": "Java 后端", "limit": 1, "category": "jobs"})
    attribution = {"projects": [
        {"project_index": 0, "name": "项目A", "all_mine": True},
    ]}
    service.generate_resumes(profile_text, indexes=[1], attribution=attribution)
    assert calls[-1]["attribution"] == attribution

    service.build_resumes(profile_text, attribution=attribution)
    assert calls[-1]["attribution"] == attribution


def test_generate_resumes_sets_name_and_contact(settings, monkeypatch,
                                                profile_text):
    """结构化档案里的姓名与联系方式必须进入简历包（头部/导出依赖它）。"""
    import career_copilot.service as service_module

    monkeypatch.setattr(
        service_module, "generate_resume",
        lambda *_args, **_kwargs: {"warnings": [], "projects": []},
    )
    service = CareerService(settings, llm=None,
                            output_dir="exports/sessions/test-identity")
    service.search({"query": "Java 后端", "limit": 1, "category": "jobs"})
    fields = {
        "name": "张三",
        "phone": "138-0013-8000",
        "email": "yyh@example.com",
        "education": [{
            "school": "河北师范大学汇华学院", "degree": "本科",
            "major": "计算机科学与技术", "period": "2024.09-2028.06",
        }],
        "availability": "尽快到岗",
    }
    packages = service.generate_resumes(
        profile_text, indexes=[1], profile_fields=fields
    )
    assert packages[0]["name"] == "张三"
    assert packages[0]["contact"]["phone"] == "138-0013-8000"
    assert packages[0]["contact"]["email"] == "yyh@example.com"
    assert packages[0]["intent"]["availability"] == "尽快到岗"


def test_generate_resumes_uses_builtin_template(settings, monkeypatch,
                                                profile_text):
    """选择内置模板时，模板结构要进入生成上下文，而不是只显示在下拉框里。"""
    import career_copilot.service as service_module

    captured: dict = {}

    def fake_generate(*_args, **kwargs):
        captured.update(kwargs)
        return {"warnings": [], "projects": []}

    monkeypatch.setattr(service_module, "generate_resume", fake_generate)
    service = CareerService(settings, llm=None,
                            output_dir="exports/sessions/test-template")
    service.search({"query": "Java 后端", "limit": 1, "category": "jobs"})
    packages = service.generate_resumes(
        profile_text, indexes=[1], template_id="tech_project"
    )
    context = captured["template_context"]
    assert "实习经历" in context
    assert "项目简介" in context or "背景与目标" in context
    assert packages[0]["layout"]["accent"] == "#2563eb"


def test_generate_resumes_without_template_clears_previous(settings, monkeypatch,
                                                          profile_text):
    """选择「不使用模板」后，不能继续沿用上一次的模板上下文。"""
    import career_copilot.service as service_module

    contexts: list[str] = []

    def fake_generate(*_args, **kwargs):
        contexts.append(kwargs.get("template_context", ""))
        return {"warnings": [], "projects": []}

    monkeypatch.setattr(service_module, "generate_resume", fake_generate)
    service = CareerService(settings, llm=None,
                            output_dir="exports/sessions/test-template-reset")
    service.search({"query": "Java 后端", "limit": 1, "category": "jobs"})
    service.generate_resumes(profile_text, indexes=[1], template_id="tech_project")
    assert "实习经历" in contexts[-1]

    service.generate_resumes(profile_text, indexes=[1])
    assert contexts[-1] == ""
    assert service.last_template is None


def test_search_marks_seen_and_hides_applied(settings, profile_text):
    """第二次搜索要能认出「搜到过」；标记已投递后可按需隐藏。"""
    service = CareerService(settings, output_dir="exports/sessions/test-feedback")
    first, _mode = service.search({"query": "Java 后端", "limit": 3, "category": "jobs"})
    target = first[0]
    assert target["is_new"] is True
    assert target["seen_label"] == "首次搜到"

    service.set_feedback(
        target["external_id"], "applied",
        url=target["url"], title=target["title"], company=target.get("company", ""),
    )
    second, _mode = service.search({"query": "Java 后端", "limit": 3, "category": "jobs"})
    row = next(item for item in second if item["external_id"] == target["external_id"])
    assert row["is_new"] is False
    assert row["feedback_status"] == "applied"
    assert row["seen_label"] != "首次搜到"

    third, _mode = service.search({
        "query": "Java 后端", "limit": 3, "category": "jobs", "hide_applied": True,
    })
    assert all(item["external_id"] != target["external_id"] for item in third)


def test_prepare_generation_scaffolds_experience(settings):
    """缺描述的实习应返回 AI 候选工作项，供生成前勾选。"""
    payload = {"items": [
        {"text": "实现订单接口开发与联调", "possibility": "high", "reason": "JD 要求接口开发"},
        {"text": "参与系统架构选型", "possibility": "low", "reason": "超出实习生常规职责"},
    ]}
    service = CareerService(
        settings, llm=FakeLLM([json.dumps(payload, ensure_ascii=False)])
    )
    data = service.prepare_generation(
        indexes=[1],
        profile_fields={"experience": [{
            "company": "字节跳动", "role": "后端开发实习生",
            "period": "2025.07-2025.09",
        }]},
    )
    experience = data["experiences"][0]
    assert [item["text"] for item in experience["candidates"]] == [
        "实现订单接口开发与联调", "参与系统架构选型",
    ]
    assert experience["candidates"][0]["possibility"] == "high"


def test_prepare_generation_skips_described_experience(settings):
    service = CareerService(settings, llm=FakeLLM([]))
    data = service.prepare_generation(
        indexes=[1],
        profile_fields={"experience": [{
            "company": "某公司", "role": "后端实习",
            "period": "2025.07-2025.09",
            "description": "参与订单接口开发与联调。",
        }]},
    )
    assert data["experiences"][0]["candidates"] == []


def test_search_only_enforces_min_match_score(settings, profile_text):
    service = CareerService(settings, llm=None,
                            output_dir="exports/sessions/test-min-score")
    service._score_jd = lambda *_args, **_kwargs: {"score": 40}
    with pytest.raises(ValueError):
        service.search_only({
            "query": "Java 后端", "limit": 3, "category": "jobs",
            "min_match_score": 60,
        }, profile_text)


def test_match_prefs_reads_intent_from_profile(settings):
    service = CareerService(settings, llm=None)
    service.last_request = {"query": "Java 后端"}
    prefs = service._match_prefs({
        "intended_city": "广州", "intended_salary": "15-20K",
    })
    assert prefs["city"] == "广州"
    assert prefs["salary"] == "15-20K"


def test_match_prefs_reads_search_filters(settings):
    """期望城市/薪资在搜索筛选区，匹配偏好要能读到。"""
    service = CareerService(settings, llm=None)
    service.last_request = {
        "query": "Java 后端", "filter_city": "广州", "filter_salary": "15-20K",
    }
    prefs = service._match_prefs({})
    assert prefs["city"] == "广州"
    assert prefs["salary"] == "15-20K"


def test_pipeline_passes_attribution_to_questions(settings, monkeypatch,
                                                  profile_text):
    """旧的 /run 流水线也要把归属确认带进问题生成，避免确认后重复追问。"""
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text",
                        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings, llm=None,
                            output_dir="exports/sessions/test-run-attribution")
    captured: dict = {}

    def fake_prepare(profile_text, **kwargs):
        captured.update(kwargs)
        return []

    service.prepare_questions = fake_prepare
    graph = build_graph(settings, service, llm=None)
    attribution = {"projects": [{"project_index": 0, "name": "项目A", "all_mine": True}]}
    run_pipeline(
        graph, "广州 Java 后端校招", profile_text,
        confirmed_request={"query": "Java 后端", "category": "jobs", "limit": 1},
        attribution=attribution,
    )
    assert captured["attribution"] == attribution
