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
    assert verdict_for(20) == ("avoid", "不建议")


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
