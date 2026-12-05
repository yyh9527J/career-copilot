"""离线评测与混合检索的回归测试。"""

from __future__ import annotations

import copy
from pathlib import Path

from career_copilot.evaluation import evaluate_case, format_report, load_cases, run_evaluation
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
