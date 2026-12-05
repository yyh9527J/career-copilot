from pathlib import Path

from career_copilot.real_jd_benchmark import (
    format_report,
    load_candidate,
    load_jobs,
    run_benchmark,
)

ROOT = Path(__file__).resolve().parents[1]


def test_load_sample_jobs_and_benchmark():
    jobs = load_jobs(ROOT / "eval" / "real_jd" / "jobs.sample.jsonl")
    candidate = load_candidate(ROOT / "eval" / "real_jd" / "candidate.json")

    assert len(jobs) == 2
    summary = run_benchmark(jobs, candidate)

    assert summary["total"] == 2
    assert 0 <= summary["average"] <= 100
    assert len(summary["rows"]) == 2
    assert summary["rows"][0]["score"] >= summary["rows"][1]["score"]
    assert summary["rows"][0]["missing_skills"] is not None


def test_format_report_has_required_sections():
    jobs = load_jobs(ROOT / "eval" / "real_jd" / "jobs.sample.jsonl")
    candidate = load_candidate(ROOT / "eval" / "real_jd" / "candidate.json")

    report = format_report(run_benchmark(jobs, candidate))

    assert "# 真实 JD 匹配测评" in report
    assert "## 排名" in report
    assert "## 高频缺口" in report
