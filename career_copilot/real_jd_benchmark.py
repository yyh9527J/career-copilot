"""真实 JD 基准：用固定、匿名化的候选人能力画像跑批量匹配。

这不是“预测录用”的模型，而是检查三件事：
1. 岗位画像解析后，技能/职责是否真的参与了打分；
2. 同一份背景在不同岗位族上的区分度是否合理；
3. 哪些技能缺口反复出现，值得补进简历或学习计划。
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from statistics import mean, median

from career_copilot.match_score import score_match
from career_copilot.matcher import match_profile


def load_jobs(path: str | Path) -> list[dict]:
    """读取 JSON 数组或 JSONL；每行必须有 id 和 title。"""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        jobs = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        data = json.loads(text)
        jobs = data if isinstance(data, list) else [data]
    for index, job in enumerate(jobs, 1):
        if not isinstance(job, dict) or not job.get("id") or not job.get("title"):
            raise ValueError(f"{path.name}:{index} 缺少 id/title")
    return jobs


def load_candidate(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not str(data.get("profile_text") or "").strip():
        raise ValueError("候选人缺少 profile_text")
    data["projects"] = list(data.get("projects") or [])
    data["prefs"] = dict(data.get("prefs") or {})
    return data


def _family(title: str) -> str:
    text = str(title or "").lower()
    if any(word in text for word in ("测试", "qa")):
        return "测试/质量"
    if any(word in text for word in ("算法", "大模型", "nlp", "具身", "机器人", "音频", "游戏ai")):
        return "算法/研究"
    if any(word in text for word in ("agent", "智能体")):
        return "Agent 应用"
    if any(word in text for word in ("全栈", "后端", "java", "go")):
        return "后端/全栈"
    return "其他应用"


def run_benchmark(jobs: list[dict], candidate: dict) -> dict:
    profile = str(candidate["profile_text"])
    projects = candidate.get("projects") or []
    prefs = candidate.get("prefs") or {}
    rows = []
    target_family = str(candidate.get("target_family") or "").strip() or None
    for job in jobs:
        scored = score_match(job, profile, projects, prefs, target_family=target_family)
        lexical = match_profile(profile, job)
        rows.append({
            "id": job["id"],
            "company": str(job.get("company") or ""),
            "title": str(job.get("title") or ""),
            "family": _family(str(job.get("title") or "")),
            "score": scored["score"],
            "verdict": scored["verdict_label"],
            "role_family": scored.get("role_family", ""),
            "direction_blocked": bool(scored.get("direction_blocked")),
            "tech_coverage": scored["tech_coverage"],
            "lexical_score": lexical["score"],
            "matched_skills": scored["matched_skills"],
            "missing_skills": scored["missing_skills"],
            "reasons": scored["reasons"][:3],
        })
    rows.sort(key=lambda item: item["score"], reverse=True)

    scores = [row["score"] for row in rows]
    missing = Counter(
        skill
        for row in rows
        for skill in row["missing_skills"]
        if str(skill).strip()
    )
    families = Counter(row["family"] for row in rows)
    verdicts = Counter(row["verdict"] for row in rows)
    return {
        "total": len(rows),
        "average": round(mean(scores), 1) if scores else 0.0,
        "median": round(median(scores), 1) if scores else 0.0,
        "max": max(scores) if scores else 0,
        "min": min(scores) if scores else 0,
        "verdicts": dict(verdicts),
        "families": dict(families),
        "missing_top": missing.most_common(12),
        "rows": rows,
    }


def format_report(summary: dict) -> str:
    lines = [
        "# 真实 JD 匹配测评",
        "",
        f"- 岗位数：{summary['total']}",
        f"- 平均分 / 中位数：{summary['average']} / {summary['median']}",
        f"- 分数区间：{summary['min']}–{summary['max']}",
        "- 结论分布：" + "、".join(
            f"{label} {count}" for label, count in summary["verdicts"].items()
        ),
        "",
        "## 岗位族",
        "",
    ]
    lines += [f"- {name}：{count} 个" for name, count in summary["families"].items()]
    lines += ["", "## 排名", "", "| 岗位 | 公司 | 分数 | 结论 | 技能覆盖 |", "|---|---|---:|---|---:|"]
    for row in summary["rows"]:
        lines.append(
            f"| {row['title']} | {row['company']} | {row['score']} | "
            f"{row['verdict']} | {row['tech_coverage']}% |"
        )
    lines += ["", "## 高频缺口", ""]
    lines += [
        f"- {skill}：{count} 个岗位" for skill, count in summary["missing_top"]
    ]
    return "\n".join(lines)


__all__ = ["format_report", "load_candidate", "load_jobs", "run_benchmark"]
