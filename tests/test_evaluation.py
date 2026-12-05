"""离线评测与混合检索的回归测试。"""

from __future__ import annotations

import copy
from pathlib import Path

from career_copilot.evaluation import evaluate_case, format_report, load_cases, run_evaluation
from career_copilot.resume_style import audit_style
from career_copilot.retrieval import rank_project_profiles


def _cases():
    return load_cases(Path(__file__).resolve().parents[1] / "eval" / "cases.jsonl")


def test_golden_cases_all_pass():
    summary = run_evaluation(_cases())
    assert summary["total"] >= 4
    assert summary["passed"] == summary["total"]
    assert summary["pass_rate"] == 1.0
    assert summary["recall_at_k"] == 1.0


def test_missing_required_keyword_marks_case_failed():
    case = copy.deepcopy(_cases()[0])
    case["expected"]["required_keywords"].append("Kubernetes")
    result = evaluate_case(case)
    assert not result["passed"]
    failed = {item["name"] for item in result["checks"] if not item["passed"]}
    assert "required_keywords" in failed


def test_hybrid_retrieval_prefers_exact_jd_skills():
    jd = {"title": "后端开发", "skills": ["Python", "FastAPI", "MySQL"]}
    projects = [
        {"name": "generic", "features": ["业务系统"], "tech_stack": ["Java"]},
        {"name": "exact", "features": ["接口开发"], "tech_stack": ["Python", "FastAPI", "MySQL"]},
        {"name": "other", "features": ["数据清洗"], "tech_stack": ["Python"]},
    ]
    ranked = rank_project_profiles(projects, jd, top_k=2)
    assert ranked[0]["name"] == "exact"


def test_report_contains_failed_check_detail():
    case = copy.deepcopy(_cases()[0])
    case["expected"]["required_keywords"].append("Kubernetes")
    summary = run_evaluation([case])
    report = format_report(summary)
    assert "[FAIL]" in report
    assert "required_keywords" in report


def _style_cases():
    return load_cases(Path(__file__).resolve().parents[1] / "eval" / "style_cases.jsonl")


def test_style_cases_all_pass():
    summary = run_evaluation(_style_cases())
    assert summary["total"] >= 2
    assert summary["passed"] == summary["total"]
    assert summary["avg_style_score"] >= 80


def test_style_audit_flags_skill_wall_and_overclaiming():
    resume = {
        "summary": "AI 应用开发",
        "self_evaluation": "学习能力强，沟通能力强，抗压能力强，责任心强，积极主动，踏实肯干。",
        "skill_groups": [
            {"label": f"技能{i}", "items": [f"技能{i}-{j}" for j in range(6)]}
            for i in range(6)
        ],
        "projects": [{
            "name": "项目",
            "responsibilities": [
                "精通 Python、Java、Go、C++ 和 Rust，熟练掌握 LangChain、LangGraph、Dify、Coze 以及各种 Agent 框架，"
                "负责从需求分析、架构设计、编码实现到测试上线的全流程，参与多个模块的开发和维护工作，"
                "协助团队完成技术方案评审和代码审查，配合产品经理推进项目落地并持续优化系统性能。"
            ],
            "outcomes": [],
        }],
    }
    report = audit_style(resume)
    assert report["style_score"] < 70
    assert report["skill_item_count"] == 36
    assert report["claim_counts"]["精通"] == 1
    assert any("技能栏" in warning for warning in report["warnings"])
    assert any("最长 bullet" in warning for warning in report["warnings"])


def test_style_audit_accepts_compact_resume():
    resume = _style_cases()[0]["resume"]
    report = audit_style(resume)
    assert report["style_score"] >= 80
    assert report["skill_item_count"] <= 12
    assert report["max_bullet_chars"] <= 100
    assert not report["warnings"]
