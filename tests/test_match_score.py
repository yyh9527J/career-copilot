"""结构化匹配评分：技术栈 / 城市 / 薪资 / 经验学历与硬条件。"""

from __future__ import annotations

from career_copilot.match_score import (
    build_family_jd,
    parse_salary,
    parse_years,
    score_match,
    verdict_for,
)


def _jd(**overrides) -> dict:
    job = {
        "title": "Java 后端开发",
        "company": "某公司",
        "city": "",
        "salary": "",
        "experience": "应届/在校",
        "education": "本科",
        "skills": ["Java", "Redis"],
        "responsibilities": ["负责后端接口开发"],
        "requirements": ["熟悉 Java 与 Redis"],
    }
    job.update(overrides)
    return job


def test_verdict_thresholds():
    assert verdict_for(80) == ("recommend", "推荐")
    assert verdict_for(65) == ("ok", "可投")
    assert verdict_for(50) == ("cautious", "谨慎")
    assert verdict_for(44) == ("avoid", "不建议")
    assert verdict_for(44, cautious_floor=40) == ("cautious", "谨慎")


def test_missing_required_skills_lower_score():
    job = _jd()
    full = score_match(job, "熟悉 Java 和 Redis，做过后端接口")
    partial = score_match(job, "只会 Java")
    assert full["score"] > partial["score"]
    assert "Redis" in partial["missing_skills"]
    assert any("Redis" in reason for reason in partial["reasons"])


def test_project_evidence_beats_profile_only():
    job = _jd()
    profile = "熟悉 Java 和 Redis"
    projects = [{
        "name": "校园二手书平台",
        "tech_stack": ["Java", "Redis"],
        "features": ["订单管理"],
        "code_points": [],
    }]
    profile_only = score_match(job, profile)
    with_project = score_match(job, profile, project_profiles=projects)
    assert with_project["score"] > profile_only["score"]
    assert with_project["evidence"]["Java"] == 1.0
    assert profile_only["evidence"]["Java"] == 0.8


def test_city_salary_dimensions_and_hard_filter():
    job = _jd(city="北京", salary="10-15K", experience="3-5年")
    prefs = {
        "city": "广州", "salary": "20K", "degree": 2, "years": 0,
        "hard_city": True, "hard_salary": True,
    }
    result = score_match(job, "熟悉 Java 和 Redis", prefs=prefs)
    assert result["city_ok"] is False
    assert result["salary_ok"] is False
    assert result["hard_blocked"] is True
    assert result["verdict"] == "avoid"
    assert any("城市" in reason for reason in result["reasons"])
    assert any("薪资" in reason for reason in result["reasons"])
    assert result["dimensions"]["tech"] > 0


def test_missing_preference_does_not_cap_score():
    job = _jd()
    result = score_match(job, "熟悉 Java 和 Redis，做过后端接口", prefs={})
    # 自述命中记 0.8，未填城市/薪资不参与计分，整体仍应达到推荐档
    assert result["score"] >= 75
    assert result["verdict"] == "recommend"


def test_parse_salary_and_years():
    assert parse_salary("15-25K") == (15.0, 25.0)
    assert parse_salary("1.5-2万") == (15.0, 20.0)
    assert parse_salary("面议") is None
    assert parse_years("3-5年") == (3.0, 5.0)
    assert parse_years("应届/在校") == (0.0, 0.0)
    assert parse_years("") is None


def test_build_family_jd_keeps_common_skills():
    jds = [
        _jd(title="Java 后端", skills=["Java", "Redis", "Kafka"]),
        _jd(title="Java 后端", skills=["Java", "Redis", "MySQL"]),
        _jd(title="Java 开发", skills=["Java", "MySQL"]),
    ]
    family = build_family_jd(jds)
    assert "Java" in family["skills"]
    assert family["family"]["jobs"] == 3
    assert family["title"] == "Java 后端"


def test_ai_app_target_blocks_test_role_even_with_skill_overlap():
    job = _jd(
        title="测试开发实习生",
        skills=["Python", "Agent", "Prompt Engineering", "评测"],
        responsibilities=["搭建测试平台与自动化用例"],
        requirements=["熟悉 Python、Agent、Prompt Engineering、评测"],
    )
    profile = "熟悉 Python、Agent、Prompt Engineering、评测，做过测试平台"
    generic = score_match(job, profile)
    targeted = score_match(job, profile, target_family="ai_app")
    assert generic["direction_blocked"] is False
    assert targeted["role_family"] == "test"
    assert targeted["direction_blocked"] is True
    assert targeted["verdict"] == "avoid"
    assert targeted["score"] < generic["score"]
    assert any("方向" in reason for reason in targeted["reasons"])


def test_ai_app_target_keeps_app_role_unblocked():
    job = _jd(
        title="AI 应用开发实习生",
        skills=["Python", "RAG", "Agent"],
        responsibilities=["开发 RAG 问答与 Agent 工具"],
        requirements=["熟悉 Python、RAG、Agent"],
    )
    result = score_match(job, "熟悉 Python、RAG、Agent", target_family="ai_app")
    assert result["role_family"] == "app"
    assert result["direction_blocked"] is False
    assert result["verdict"] != "avoid"


def test_alternative_skill_list_counts_as_one_requirement():
    job = _jd(
        title="AI 应用开发实习生",
        skills=["Python", "Java", "TypeScript"],
        responsibilities=["开发 AI 应用"],
        requirements=["熟悉 Python/Java/TypeScript 中至少一种编程语言"],
    )
    result = score_match(
        job, "熟悉 Python，做过 AI 应用", target_family="ai_app",
        prefs={"city": "北京", "days_per_week": 4, "months": 6},
    )
    assert result["missing_skills"] == []
    assert result["tech_coverage"] >= 80


def test_six_day_internship_is_hard_blocked():
    job = _jd(
        title="AI 应用开发实习生",
        skills=["Python", "Agent"],
        responsibilities=["开发 AI 应用"],
        requirements=["熟悉 Python、Agent", "每周需在岗 6 天，连续实习 3 个月"],
    )
    result = score_match(
        job, "熟悉 Python、Agent，做过 AI 应用", target_family="ai_app",
        prefs={"city": "北京", "days_per_week": 4, "months": 6},
    )
    assert result["schedule_blocked"] is True
    assert result["verdict"] == "avoid"
    assert any("6 天" in reason for reason in result["reasons"])


def test_product_role_is_soft_direction_penalty():
    job = _jd(
        title="AI 产品实习生",
        skills=["Agent", "LLM", "数据分析"],
        responsibilities=["做 AI 产品需求与用户研究"],
        requirements=["了解 Agent、LLM、数据分析"],
    )
    result = score_match(
        job, "熟悉 Agent、LLM、数据分析，做过产品项目", target_family="ai_app",
        prefs={"city": "北京", "days_per_week": 4, "months": 6},
    )
    assert result["role_family"] == "product"
    assert result["direction_blocked"] is False
    assert result["verdict"] != "avoid"


def test_product_manager_is_hard_blocked_for_ai_app():
    job = _jd(
        title="AI 产品经理实习生",
        skills=["Agent", "LLM", "数据分析"],
        responsibilities=["做 AI 产品需求与用户研究"],
        requirements=["了解 Agent、LLM、数据分析"],
    )
    result = score_match(
        job, "熟悉 Agent、LLM、数据分析，做过产品项目", target_family="ai_app",
        prefs={"city": "北京", "days_per_week": 4, "months": 6},
    )
    assert result["role_family"] == "product"
    assert result["direction_blocked"] is True
    assert result["verdict"] == "avoid"


def test_ai_backend_is_soft_direction_penalty():
    job = _jd(
        title="AI 后端开发实习生",
        skills=["Python", "FastAPI", "MySQL"],
        responsibilities=["开发 AI 服务后端"],
        requirements=["熟悉 Python、FastAPI、MySQL"],
    )
    result = score_match(
        job, "熟悉 Python、FastAPI、MySQL，做过后端", target_family="ai_app",
        prefs={"city": "北京", "days_per_week": 4, "months": 6},
    )
    assert result["role_family"] == "backend"
    assert result["direction_blocked"] is False
    assert result["verdict"] != "avoid"


def test_alternative_phrase_with_one_of_language_is_one_group():
    job = _jd(
        title="AI 应用开发实习生",
        skills=["Golang", "Java", "PHP", "Python", "C++"],
        responsibilities=["开发 AI 应用"],
        requirements=["至少熟练掌握 Golang/Java/PHP/Python/C++ 一门编程语言"],
    )
    result = score_match(
        job, "熟悉 Python，做过 AI 应用", target_family="ai_app",
        prefs={"city": "广州", "days_per_week": 4, "months": 6},
    )
    assert result["missing_skills"] == []
    assert result["tech_coverage"] >= 80


def test_skill_synonyms_match_across_jd_and_profile():
    job = _jd(
        title="AI 应用开发实习生",
        skills=["Golang", "FunctionCall", "大模型"],
        responsibilities=["开发 Agent 工具"],
        requirements=["熟悉 Golang、FunctionCall、大模型"],
    )
    result = score_match(
        job, "熟悉 Go、Function Calling、LLM，做过 AI 应用",
        target_family="ai_app",
    )
    assert result["missing_skills"] == []
    assert set(result["matched_skills"]) == {"Golang", "FunctionCall", "大模型"}


def test_degree_field_is_used_when_education_absent():
    job = _jd(education="")
    job["degree"] = "硕士"
    result = score_match(
        job,
        "熟悉 Java 与 Redis，本科在读",
        prefs={"degree": 2},
    )
    assert any("学历要求 硕士" in reason for reason in result["reasons"])


def test_master_only_degree_is_hard_blocked_for_bachelor():
    job = _jd(education="硕士")
    result = score_match(
        job,
        "熟悉 Java 与 Redis，本科在读",
        prefs={"degree": 2},
    )
    assert result["degree_blocked"] is True
    assert result["verdict"] == "avoid"
    assert result["score"] <= 35


def test_llm_app_development_is_app_not_algorithm():
    job = _jd(
        title="AI 大模型应用开发实习生",
        skills=["Python", "LLM", "RAG", "Agent"],
        responsibilities=["开发大模型应用与知识库问答"],
        requirements=["熟悉 Python、LLM、RAG、Agent"],
    )
    result = score_match(
        job, "熟悉 Python、LLM、RAG、Agent，做过大模型应用",
        target_family="ai_app",
        prefs={"city": "上海", "days_per_week": 4, "months": 6},
    )
    assert result["role_family"] == "app"
    assert result["direction_blocked"] is False
    assert result["verdict"] != "avoid"

    algorithm = score_match(
        _jd(
            title="大模型算法工程师",
            skills=["Python", "PyTorch", "LLM"],
            responsibilities=["做大模型训练与算法研究"],
            requirements=["熟悉 Python、PyTorch、LLM"],
        ),
        "熟悉 Python、PyTorch、LLM，做过算法研究",
        target_family="ai_app",
    )
    assert algorithm["role_family"] == "algorithm"


def test_ai_app_target_marks_plain_fullstack_as_backend():
    job = _jd(
        title="全栈研发工程师",
        skills=["Python", "SQL", "Git", "FastAPI"],
        responsibilities=["开发业务系统前后端"],
        requirements=["熟悉 Python、SQL、Git、FastAPI"],
    )
    result = score_match(job, "熟悉 Python、SQL、Git、FastAPI", target_family="ai_app")
    assert result["role_family"] == "backend"
    assert result["direction_blocked"] is True
    assert result["verdict"] == "avoid"


def test_transferable_framework_skill_gets_partial_credit():
    job = _jd(
        title="AI 应用开发实习生",
        skills=["Python", "LangChain", "RAG", "Agent"],
        responsibilities=["用 LangChain 搭建知识库问答"],
        requirements=["熟悉 Python、LangChain、RAG、Agent"],
    )
    result = score_match(
        job,
        "熟悉 Python、LangGraph、RAG、Agent，做过 Agent 项目",
        target_family="ai_app",
        prefs={"city": "上海", "days_per_week": 4, "months": 6},
    )
    assert "LangChain" in result["matched_skills"]
    assert result["tech_coverage"] >= 70


def test_grad_year_gate_blocks_26_jie():
    job = _jd(
        title="26届校招-AI Agent开发",
        skills=["Python", "Agent", "RAG"],
        responsibilities=["Agent 应用开发"],
        requirements=["2026 届本科及以上"],
    )
    result = score_match(
        job,
        "熟悉 Python、Agent、RAG，2027/2028 届本科",
        target_family="ai_app",
        prefs={"city": "上海", "days_per_week": 4, "months": 6, "grad_years": [2027, 2028]},
    )
    assert result["grad_year_blocked"] is True
    assert result["verdict"] == "avoid"
    assert result["score"] <= 35


def test_grad_year_gate_allows_2027_2028():
    job = _jd(
        title="2027/2028届 AI 应用开发",
        skills=["Python", "Agent", "RAG"],
        responsibilities=["Agent 应用开发"],
        requirements=["2027/2028 届本科及以上"],
    )
    result = score_match(
        job,
        "熟悉 Python、Agent、RAG，2027/2028 届本科",
        target_family="ai_app",
        prefs={"city": "上海", "days_per_week": 4, "months": 6, "grad_years": [2027, 2028]},
    )
    assert result["grad_year_blocked"] is False
