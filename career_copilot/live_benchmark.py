"""真实岗位 × 真实模型的生成结果汇总。

离线匹配 benchmark 只看“像不像”，这里把模型真正生成的简历逐份审计：
质量分、写法分、证据分、JD 覆盖、适配结论，以及结构缺陷（职位/项目缺失）。
"""

from __future__ import annotations

import json
from pathlib import Path
from statistics import mean

from career_copilot.fit_gate import FIT_LABELS, assess_fit
from career_copilot.resume_quality import audit_resume


def _avg(values: list[float]) -> float:
    return round(mean(values), 1) if values else 0.0


def _load_json(path: Path, default):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def load_live_results(output_dir: Path | str, jobs_path: Path | str,
                      candidate_path: Path | str) -> list[dict]:
    """读取一次 live 评测的逐岗位 JSON，并重新计算质量/证据。"""
    output_dir = Path(output_dir)
    candidate = _load_json(Path(candidate_path), {})
    jobs_raw = _load_json(Path(jobs_path), {"jobs": []})
    jobs = jobs_raw.get("jobs", jobs_raw) if isinstance(jobs_raw, dict) else jobs_raw
    job_map = {str(job.get("id")): job for job in jobs or [] if isinstance(job, dict)}

    results: list[dict] = []
    for path in sorted(output_dir.glob("real-*.json")):
        raw = _load_json(path, {})
        job_id = str(raw.get("id") or path.stem)
        job = job_map.get(job_id, {})
        resume = raw.get("resume") or {}
        quality = audit_resume(
            resume, job, profile_text=str(candidate.get("profile_text") or ""),
            project_profiles=candidate.get("projects") or [],
        )
        fit = assess_fit(
            {"score": raw.get("match_score", 0), "tech_coverage": quality.get(
                "keyword_coverage", 0) * 100,
             "missing_skills": raw.get("missing_skills") or []},
            job,
        )
        experience = resume.get("experience") or []
        results.append({
            "id": job_id,
            "title": raw.get("title") or job.get("title") or "",
            "company": raw.get("company") or job.get("company") or "",
            "success": not raw.get("error"),
            "match_score": raw.get("match_score", 0),
            "quality_score": quality["score"],
            "style_score": quality["style_score"],
            "evidence_score": (quality.get("evidence") or {}).get("score", 0),
            "coverage": quality["keyword_coverage"],
            "metric_count": quality["metric_count"],
            "role_ok": bool(experience and all(
                str(item.get("role") or "").strip() for item in experience
            )),
            "project_count": len(resume.get("projects") or []),
            "fit_status": fit["status"],
            "fit_label": fit["label"],
            "warnings": quality["warnings"][:4],
        })
    return results


def summarize(results: list[dict]) -> dict:
    total = len(results)
    fit_distribution = {key: 0 for key in FIT_LABELS}
    for result in results:
        fit_distribution[result["fit_status"]] = fit_distribution.get(
            result["fit_status"], 0
        ) + 1
    return {
        "total": total,
        "success": sum(1 for result in results if result["success"]),
        "avg_quality": _avg([result["quality_score"] for result in results]),
        "avg_style": _avg([result["style_score"] for result in results]),
        "avg_evidence": _avg([result["evidence_score"] for result in results]),
        "avg_coverage": _avg([result["coverage"] for result in results]),
        "avg_match": _avg([result["match_score"] for result in results]),
        "role_ok": sum(1 for result in results if result["role_ok"]),
        "projects_ge_2": sum(1 for result in results if result["project_count"] >= 2),
        "fit_distribution": fit_distribution,
    }


def format_report(summary: dict, results: list[dict]) -> str:
    distribution = summary["fit_distribution"]
    lines = [
        "# 真实岗位 × 真实模型生成评测",
        "",
        "> 这是生成质量与适配度的诊断，不是面试通过率预测。数字只反映当前素材、"
        "当前 prompt 和当前 JD 解析质量。",
        "",
        "## 汇总",
        "",
        f"- 岗位数：{summary['total']}，成功：{summary['success']}",
        f"- 质量分：{summary['avg_quality']}｜写法分：{summary['avg_style']}｜"
        f"证据分：{summary['avg_evidence']}",
        f"- JD 覆盖：{summary['avg_coverage'] * 100:.0f}%｜匹配分：{summary['avg_match']}",
        f"- 职位名完整：{summary['role_ok']}/{summary['total']}｜"
        f"项目≥2：{summary['projects_ge_2']}/{summary['total']}",
        "- 适配分布：" + "、".join(
            f"{FIT_LABELS.get(key, key)} {count}" for key, count in distribution.items()
        ),
        "",
        "## 逐岗位",
        "",
        "| 岗位 | 公司 | 匹配 | 质量 | 写法 | 证据 | 覆盖 | 适配 | 结构 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for result in results:
        structure = (
            ("职位" if result["role_ok"] else "缺职位")
            + f" / 项目{result['project_count']}"
        )
        lines.append(
            f"| {result['title']} | {result['company']} | {result['match_score']} | "
            f"{result['quality_score']} | {result['style_score']} | "
            f"{result['evidence_score']} | {result['coverage'] * 100:.0f}% | "
            f"{result['fit_label']} | {structure} |"
        )
    lines += [
        "",
        "## 怎么读",
        "",
        "- 质量/写法高但匹配低：系统把一份好简历写给了不合适的岗位，应触发适配门禁。",
        "- 证据分低：bullet 里有无法在素材中核验的数字或强断言，投递前必须删改。",
        "- JD 覆盖低：真实技能缺口，不能用改写简历解决；应补项目或换岗位。",
    ]
    return "\n".join(lines)


def run_live_benchmark(output_dir: Path | str, jobs_path: Path | str,
                       candidate_path: Path | str) -> tuple[dict, list[dict]]:
    results = load_live_results(output_dir, jobs_path, candidate_path)
    return summarize(results), results


__all__ = [
    "load_live_results", "summarize", "format_report", "run_live_benchmark",
]
