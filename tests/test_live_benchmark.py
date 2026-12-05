"""live 评测汇总：只读本地结果，不联网、不调用模型。"""

import json

from career_copilot.live_benchmark import (
    format_report,
    load_live_results,
    run_live_benchmark,
    summarize,
)


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _setup(tmp_path):
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    jobs = {"jobs": [
        {"id": "real-01", "title": "后端实习", "company": "A 公司",
         "requirements": ["熟悉 Python"], "skills": ["Python"]},
        {"id": "real-02", "title": "算法实习", "company": "B 公司",
         "requirements": ["熟悉 C++"], "skills": ["C++"]},
    ]}
    candidate = {
        "profile_text": "熟悉 Python，做过 FastAPI 项目",
        "projects": [{"name": "文档助手", "features": ["FastAPI 接口"]}],
    }
    _write(tmp_path / "jobs.json", jobs)
    _write(tmp_path / "candidate.json", candidate)
    _write(outputs / "real-01.json", {
        "id": "real-01", "title": "后端实习", "company": "A 公司",
        "match_score": 70, "missing_skills": [],
        "resume": {
            "summary": "Python 后端", "skills": ["Python", "FastAPI"],
            "experience": [{"company": "A 公司", "role": "后端实习",
                            "responsibilities": ["使用 Python 和 FastAPI 开发接口"]}],
            "projects": [{"name": "文档助手", "bullets": ["实现 FastAPI 接口"]}],
        },
    })
    _write(outputs / "real-02.json", {
        "id": "real-02", "title": "算法实习", "company": "B 公司",
        "match_score": 20, "missing_skills": ["C++"],
        "resume": {
            "summary": "算法", "skills": ["Python"],
            "experience": [], "projects": [],
        },
    })
    return outputs, tmp_path / "jobs.json", tmp_path / "candidate.json"


def test_summary_and_fit_distribution(tmp_path):
    outputs, jobs, candidate = _setup(tmp_path)
    summary, results = run_live_benchmark(outputs, jobs, candidate)
    assert summary["total"] == 2
    assert summary["success"] == 2
    assert summary["fit_distribution"]["good"] == 1
    assert summary["fit_distribution"]["blocked"] == 1
    assert results[1]["coverage"] == 0
    assert all("evidence_score" in item for item in results)


def test_report_contains_disclaimer_and_table(tmp_path):
    outputs, jobs, candidate = _setup(tmp_path)
    summary, results = run_live_benchmark(outputs, jobs, candidate)
    report = format_report(summary, results)
    assert "不是面试通过率预测" in report
    assert "| 后端实习 | A 公司 |" in report
    assert "适配分布" in report


def test_missing_outputs_is_empty_not_crash(tmp_path):
    outputs = tmp_path / "none"
    jobs = tmp_path / "jobs.json"
    candidate = tmp_path / "candidate.json"
    _write(jobs, {"jobs": []})
    _write(candidate, {})
    results = load_live_results(outputs, jobs, candidate)
    assert results == []
    assert summarize(results)["total"] == 0
