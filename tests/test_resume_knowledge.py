"""简历写作知识库：加载、缓存、提示词注入与防事实泄漏。"""

from __future__ import annotations

import json

from career_copilot.highlights import mine_highlights
from career_copilot.resume import (
    _clean_resume,
    _extract_usage,
    generate_resume,
)
from career_copilot.resume_knowledge import load_resume_knowledge, select_example_texts
from tests.fakes import FakeLLM


def test_load_resume_knowledge_reads_rules_and_examples(tmp_path):
    (tmp_path / "rules.md").write_text("细则一：动词开头", encoding="utf-8")
    (tmp_path / "packaging.md").write_text("包装一：用作品代替经历", encoding="utf-8")
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "01_backend.md").write_text("项目经历示例正文", encoding="utf-8")

    knowledge = load_resume_knowledge(tmp_path)

    assert "动词开头" in knowledge["guidelines"]
    assert "用作品代替经历" in knowledge["packaging"]
    assert "项目经历示例正文" in knowledge["examples"]
    assert set(knowledge["sources"]) == {"rules.md", "packaging.md", "01_backend.md"}
    assert knowledge["warnings"] == []


def test_bundled_docs_cover_hr_and_video_principles():
    knowledge = load_resume_knowledge()
    assert "卡点" in knowledge["guidelines"]
    assert "关键动作" in knowledge["guidelines"]
    assert "对口实习" in knowledge["hr_view"]
    assert "6 秒" in knowledge["hr_view"]
    assert "电话" in knowledge["hr_view"]
    assert "证据选择" in knowledge["hr_view"]
    assert "八类样式" in knowledge["style_guide"]
    assert "公共底线" in knowledge["style_guide"]
    assert "白底" in knowledge["style_guide"]
    assert "强调只作用于数字" in knowledge["style_guide"]
    assert "第一行" in knowledge["guidelines"]
    assert "身份" in knowledge["guidelines"]
    assert "可验证" in knowledge["packaging"]
    assert "难点" in knowledge["packaging"]
    assert "岗位语言" in knowledge["packaging"]
    assert "三无" in knowledge["packaging"]
    assert "三无" in knowledge["hr_view"]


def test_load_resume_knowledge_reads_style_and_hr(tmp_path):
    (tmp_path / "rules.md").write_text("写作细则", encoding="utf-8")
    (tmp_path / "packaging.md").write_text("包装细则", encoding="utf-8")
    (tmp_path / "style.md").write_text("样式细则：留白与层级", encoding="utf-8")
    (tmp_path / "hr_view.md").write_text("HR 视角：六秒可读", encoding="utf-8")
    knowledge = load_resume_knowledge(tmp_path)
    assert "留白" in knowledge["style_guide"]
    assert "六秒" in knowledge["hr_view"]
    assert {"style.md", "hr_view.md"} <= set(knowledge["sources"])


def test_load_resume_knowledge_missing_dir_returns_empty(tmp_path):
    knowledge = load_resume_knowledge(tmp_path / "not-exists")

    assert knowledge["guidelines"] == ""
    assert knowledge["packaging"] == ""
    assert knowledge["examples"] == ""
    assert knowledge["sources"] == []


def test_load_resume_knowledge_image_degrades_with_warning(tmp_path):
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "resume.png").write_bytes(b"not-a-real-image")

    knowledge = load_resume_knowledge(tmp_path)

    assert knowledge["guidelines"] == ""
    # OCR 依赖缺失或图片无效时都必须给出提示，而不是抛异常
    assert knowledge["warnings"]


def test_load_resume_knowledge_cache_refreshes_on_change(tmp_path):
    rules = tmp_path / "rules.md"
    rules.write_text("旧细则", encoding="utf-8")
    assert "旧细则" in load_resume_knowledge(tmp_path)["guidelines"]

    rules.write_text("新的写作细则内容", encoding="utf-8")

    assert "新的写作细则内容" in load_resume_knowledge(tmp_path)["guidelines"]


def test_default_knowledge_is_curated():
    knowledge = load_resume_knowledge()

    assert knowledge["guidelines"]
    assert knowledge["packaging"]
    assert len(knowledge["example_items"]) >= 3
    assert all(item["text"] for item in knowledge["example_items"])
    assert knowledge["version"]
    assert not knowledge["warnings"]


def test_long_rules_truncate_with_warning(tmp_path):
    (tmp_path / "rules.md").write_text("细" * 4100, encoding="utf-8")

    knowledge = load_resume_knowledge(tmp_path)

    assert len(knowledge["guidelines"]) <= 4100
    assert any("截断" in warning for warning in knowledge["warnings"])


def test_select_example_texts_prefers_jd_relevant(tmp_path):
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "backend.md").write_text(
        "---\nrole: 后端\nkeywords: Java, Redis\npriority: 1\n---\n后端范例正文",
        encoding="utf-8",
    )
    (examples / "frontend.md").write_text(
        "---\nrole: 前端\nkeywords: React, TypeScript\npriority: 1\n---\n前端范例正文",
        encoding="utf-8",
    )
    knowledge = load_resume_knowledge(tmp_path)

    text = select_example_texts(
        knowledge, {"title": "Java 后端", "skills": ["Java", "Redis"]}, limit=1,
    )

    assert "后端范例正文" in text
    assert "前端范例正文" not in text
    assert "priority" not in text


def test_select_example_texts_prefers_priority_without_jd(tmp_path):
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "low.md").write_text(
        "---\npriority: 1\n---\n低优先范例", encoding="utf-8",
    )
    (examples / "high.md").write_text(
        "---\npriority: 9\n---\n高优先范例", encoding="utf-8",
    )
    knowledge = load_resume_knowledge(tmp_path)

    text = select_example_texts(knowledge, {}, limit=1)

    assert "高优先范例" in text
    assert "低优先范例" not in text


def test_select_example_texts_respects_budget(tmp_path):
    examples = tmp_path / "examples"
    examples.mkdir()
    for index in range(3):
        (examples / f"0{index}.md").write_text(
            "---\npriority: 1\n---\n" + "内容" * 60, encoding="utf-8",
        )
    knowledge = load_resume_knowledge(tmp_path)

    text = select_example_texts(knowledge, {}, max_chars=200)

    assert text.count("### 范例") == 1
    assert len(text) <= 220


def test_default_examples_exclude_unrelated_roles():
    knowledge = load_resume_knowledge()

    text = select_example_texts(
        knowledge,
        {"title": "Java 后端", "skills": ["Java", "Spring Boot", "MySQL", "Redis"]},
    )

    assert "01_backend" in text
    assert "02_frontend" not in text
    assert "03_agent_infra" not in text


def test_agent_jd_does_not_inject_backend_example():
    knowledge = load_resume_knowledge()

    text = select_example_texts(
        knowledge,
        {"title": "AI 应用开发工程师",
         "skills": ["Python", "LangGraph", "LLM"]},
    )

    assert "03_agent_infra" in text
    assert "01_backend" not in text


def test_select_example_texts_skips_unrelated_examples(tmp_path):
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "frontend.md").write_text(
        "---\nkeywords: React\n---\n熟悉 JavaScript 与前端开发",
        encoding="utf-8",
    )
    knowledge = load_resume_knowledge(tmp_path)

    # Java 不应命中 JavaScript，岗位完全不相关时宁可不注入范例
    text = select_example_texts(
        knowledge, {"title": "Java 后端", "skills": ["Java"]},
    )

    assert text == ""


def test_highlights_prompt_includes_packaging():
    captured = {}

    class CaptureLLM:
        def invoke(self, messages):
            captured["prompt"] = messages[0].content
            return "{}"

    mine_highlights(
        [{"name": "P"}], {"title": "后端"}, "我会 Java",
        llm=CaptureLLM(), knowledge={"packaging": "包装标记PACK"},
    )

    assert "包装标记PACK" in captured["prompt"]


def test_generate_resume_adds_packaging_notice_and_metadata():
    payload = {
        "summary": "后端开发", "skills": ["Java"], "experience": [],
        "projects": [], "education": [], "suggestions": [],
    }
    knowledge = {
        "guidelines": "", "packaging": "包装技巧", "examples": "",
        "example_items": [], "version": "abc123",
    }

    resume = generate_resume(
        "我会 Java", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        knowledge=knowledge,
    )

    assert "包装" in resume["notice"]
    assert resume["knowledge"]["version"] == "abc123"
    assert resume["knowledge"]["rules"]
    assert resume["knowledge"]["rules_version"]
    assert resume["metrics"]["prompt_chars"] > 0
    assert resume["metrics"]["elapsed_ms"] >= 0


def test_extract_usage_supports_langchain_fields():
    class Response:
        usage_metadata = {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}
        response_metadata = {"token_usage": {
            "prompt_tokens": 999,
            "prompt_cache_hit_tokens": 80,
            "prompt_cache_miss_tokens": 40,
        }}

    assert _extract_usage(Response()) == {
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "total_tokens": 150,
        "cache_hit_tokens": 80,
        "cache_miss_tokens": 40,
    }


def test_cross_project_duplicate_bullets_are_removed():
    data = {
        "projects": [
            {"name": "项目A", "bullets": ["优化订单接口性能，QPS 提升 30%"]},
            {"name": "项目B", "bullets": [
                "优化订单接口性能，QPS 提升 30%",
                "实现库存扣减",
            ]},
        ],
    }
    source = "项目A 项目B 优化订单接口性能 QPS 提升 30% 实现库存扣减"

    result = _clean_resume(data, source)

    assert result["projects"][1]["bullets"] == ["实现库存扣减"]


def test_similar_projects_trigger_differentiation_warning():
    data = {
        "projects": [
            {"name": "项目A", "bullets": ["优化订单接口性能，QPS 提升 30%"]},
            {"name": "项目B", "bullets": ["优化订单查询性能，QPS 提升 30%"]},
        ],
    }
    source = "项目A 项目B 优化订单接口性能 优化订单查询性能 QPS 提升 30%"

    result = _clean_resume(data, source)

    assert any("相似" in warning for warning in result["warnings"])


def test_prompt_contains_guidelines_and_examples():
    captured = {}

    class CaptureLLM:
        def invoke(self, messages):
            captured["prompt"] = messages[0].content
            return json.dumps({
                "summary": "后端开发", "skills": ["Java"], "experience": [],
                "projects": [], "education": [], "suggestions": [],
            }, ensure_ascii=False)

    generate_resume(
        "我会 Java", {}, {}, CaptureLLM(),
        knowledge={
            "guidelines": "细则标记GUIDE",
            "packaging": "包装标记PACK",
            "style_guide": "样式标记STYLE",
            "hr_view": "HR标记HR",
            "examples": "范例标记SAMPLE",
        },
        rules="包装标记PACK",
    )

    prompt = captured["prompt"]
    assert "细则标记GUIDE" in prompt
    assert "包装标记PACK" in prompt
    assert "样式标记STYLE" in prompt
    assert "HR标记HR" in prompt
    assert "范例标记SAMPLE" in prompt
    assert "<guidelines>" in prompt and "<rules>" in prompt
    assert "<style_guide>" in prompt and "<hr_view>" in prompt


def test_generate_resume_uses_profile_fields_for_rule_selection():
    captured = {}

    class CaptureLLM:
        def invoke(self, messages):
            captured["prompt"] = messages[0].content
            return json.dumps({
                "summary": "后端开发", "skills": ["Java"], "experience": [],
                "projects": [], "education": [], "suggestions": [],
            }, ensure_ascii=False)

    generate_resume(
        "我会 Java", {"title": "Java 后端"}, {}, CaptureLLM(),
        profile_fields={"experience": [{"company": "某公司", "role": "后端工程师"}]},
    )

    assert "社招" in captured["prompt"]


def test_example_facts_do_not_leak_into_resume():
    """范例里的事实（公司/数字）即使被模型照抄，也会被防幻觉清洗拦下。"""
    payload = {
        "summary": "后端开发", "skills": ["Java"],
        "experience": [{"company": "云杉科技", "role": "后端实习生",
                        "bullets": ["将接口 P95 延迟降低 60%"]}],
        "education": [], "suggestions": [],
    }
    knowledge = {
        "guidelines": "",
        "examples": "范例：云杉科技 后端实习生 将接口 P95 延迟降低 60%",
    }

    resume = generate_resume(
        "我会 Java", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        knowledge=knowledge,
    )

    assert resume["experience"] == []
    assert resume["warnings"]
