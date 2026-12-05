"""离线评测：用固定样本量化简历质量、关键词覆盖与项目检索效果。

这个模块刻意不调用大模型：它评估的是生成后的结果和检索策略，便于在 CI
或本地反复运行。真实生成效果可以先用 live 流程生成 resume JSON，再喂给
同一套指标，避免评测本身依赖网络。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from statistics import mean

from career_copilot.resume_quality import audit_resume
from career_copilot.retrieval import rank_project_profiles

METRIC_PATTERN = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|ms|s|万|个|条|次|人|倍|小时|分钟|天|周|月|QPS|qps)"
)


def _text(value) -> str:
    return str(value or "").strip()


def resume_text(resume: dict) -> str:
    """把简历压成可检索文本；与质量闸门的口径保持一致。"""
    sections = [*(resume.get("experience") or []), *(resume.get("projects") or [])]
    parts = [
        _text(resume.get("summary")),
        _text(resume.get("self_evaluation")),
        *[str(skill) for skill in resume.get("skills") or []],
        *[
            str(item)
            for group in resume.get("skill_groups") or []
            for item in group.get("items") or []
        ],
        *[
            " ".join([
                _text(item.get("background")),
                *[str(x) for x in item.get("responsibilities") or []],
                *[str(x) for x in item.get("outcomes") or []],
                *[str(x) for x in item.get("bullets") or []],
            ])
            for item in sections
        ],
    ]
    return "\n".join(parts)


def load_cases(path: str | Path) -> list[dict]:
    """读取 JSONL；空行和 # 注释跳过，结构错误直接报出行号。"""
    cases: list[dict] = []
    path = Path(path)
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{line_no} 不是合法 JSON：{exc}") from exc
        if not isinstance(case, dict) or not case.get("id"):
            raise ValueError(f"{path.name}:{line_no} 缺少 id")
        cases.append(case)
    return cases


def _check(name: str, passed: bool, detail: str = "") -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail}


def evaluate_case(case: dict) -> dict:
    """检查单个简历样本；指标全部由 expected 显式声明，避免“看着像好简历”。"""
    resume = case.get("resume") or {}
    jd = case.get("jd") or {}
    expected = case.get("expected") or {}
    text = resume_text(resume)
    audit = audit_resume(resume, jd)
    checks: list[dict] = []

    required = [str(item) for item in expected.get("required_keywords") or []]
    missing = [item for item in required if item.lower() not in text.lower()]
    checks.append(_check(
        "required_keywords", not missing,
        f"缺少：{'、'.join(missing)}" if missing else f"命中 {len(required)} 个",
    ))

    forbidden = [str(item) for item in expected.get("forbidden_keywords") or []]
    hit = [item for item in forbidden if item.lower() in text.lower()]
    checks.append(_check("forbidden_keywords", not hit, f"出现：{'、'.join(hit)}" if hit else "未出现"))

    min_metrics = int(expected.get("min_metric_count") or 0)
    checks.append(_check(
        "metric_count", audit["metric_count"] >= min_metrics,
        f"{audit['metric_count']} / 至少 {min_metrics}",
    ))

    min_coverage = float(expected.get("min_keyword_coverage") or 0)
    checks.append(_check(
        "jd_keyword_coverage", audit["keyword_coverage"] >= min_coverage,
        f"{audit['keyword_coverage']:.0%} / 至少 {min_coverage:.0%}",
    ))

    max_bullets = int(expected.get("max_bullets") or 0)
    bullets = audit["responsibility_count"] + audit["outcome_count"]
    if max_bullets:
        checks.append(_check("bullet_budget", bullets <= max_bullets, f"{bullets} / 最多 {max_bullets}"))

    style = audit.get("style") or {}
    max_skill_items = int(expected.get("max_skill_items") or 0)
    if max_skill_items:
        actual = style.get("skill_item_count", 0)
        checks.append(_check("skill_wall", actual <= max_skill_items, f"{actual} / 最多 {max_skill_items}"))

    max_jingtong = int(expected.get("max_jingtong") or 0)
    if max_jingtong:
        actual = (style.get("claim_counts") or {}).get("精通", 0)
        checks.append(_check("jingtong_claims", actual <= max_jingtong, f"{actual} / 最多 {max_jingtong}"))

    max_bullet_chars = int(expected.get("max_bullet_chars") or 0)
    if max_bullet_chars:
        actual = style.get("max_bullet_chars", 0)
        checks.append(_check("bullet_length", actual <= max_bullet_chars, f"{actual} / 最多 {max_bullet_chars} 字"))

    max_weak_starts = int(expected.get("max_weak_starts") or 0)
    if max_weak_starts:
        actual = style.get("weak_start_count", 0)
        checks.append(_check("weak_verbs", actual <= max_weak_starts, f"{actual} / 最多 {max_weak_starts}"))

    min_style_score = float(expected.get("min_style_score") or 0)
    if min_style_score:
        actual = style.get("style_score", 0)
        checks.append(_check("style_score", actual >= min_style_score, f"{actual} / 至少 {min_style_score}"))

    pass_checks = all(item["passed"] for item in checks)
    return {
        "id": str(case.get("id")),
        "passed": pass_checks,
        "score": audit["score"],
        "style_score": style.get("style_score", 0),
        "keyword_coverage": audit["keyword_coverage"],
        "metric_count": audit["metric_count"],
        "checks": checks,
        "warnings": audit["warnings"],
    }


def evaluate_retrieval(case: dict) -> dict | None:
    """评估项目召回：relevant_projects 是人工标注的相关项目名。"""
    projects = case.get("projects") or []
    relevant = [str(item) for item in case.get("relevant_projects") or []]
    if not projects or not relevant:
        return None
    jd = case.get("jd") or {}
    top_k = min(3, len(projects))
    ranked = rank_project_profiles(projects, jd, top_k=top_k)
    names = [str(item.get("name") or "") for item in ranked]
    hits = [name for name in relevant if name in names]
    recall = len(hits) / len(relevant)
    rr = 0.0
    for index, name in enumerate(names, 1):
        if name in relevant:
            rr = 1.0 / index
            break
    return {
        "id": str(case.get("id")),
        "recall_at_k": recall,
        "mrr": rr,
        "ranked": names,
        "relevant": relevant,
    }


def run_evaluation(cases: list[dict]) -> dict:
    """聚合所有样本；passed 要求简历检查与检索检查同时通过。"""
    results = []
    retrievals = []
    for case in cases:
        item = evaluate_case(case)
        retrieval = evaluate_retrieval(case)
        if retrieval is not None:
            item["retrieval"] = retrieval
            min_recall = float((case.get("expected") or {}).get("min_recall_at_k", 0))
            item["passed"] = item["passed"] and retrieval["recall_at_k"] >= min_recall
            if retrieval["recall_at_k"] < min_recall:
                item["checks"].append(_check(
                    "retrieval_recall", False,
                    f"{retrieval['recall_at_k']:.0%} / 至少 {min_recall:.0%}",
                ))
            retrievals.append(retrieval)
        results.append(item)

    total = len(results)
    passed = sum(1 for item in results if item["passed"])
    return {
        "total": total,
        "passed": passed,
        "pass_rate": round(passed / total, 3) if total else 0.0,
        "avg_score": round(mean(item["score"] for item in results), 1) if results else 0.0,
        "avg_style_score": round(mean(item["style_score"] for item in results), 1) if results else 0.0,
        "avg_coverage": round(mean(item["keyword_coverage"] for item in results), 3) if results else 0.0,
        "recall_at_k": round(mean(item["recall_at_k"] for item in retrievals), 3) if retrievals else 0.0,
        "mrr": round(mean(item["mrr"] for item in retrievals), 3) if retrievals else 0.0,
        "retrieval_total": len(retrievals),
        "cases": results,
    }


def format_report(summary: dict) -> str:
    lines = [
        "Career Copilot 离线评测",
        f"样本 {summary['total']} 个｜通过 {summary['passed']} 个｜通过率 {summary['pass_rate']:.0%}",
        f"平均质量分 {summary['avg_score']}｜写法分 {summary['avg_style_score']}｜JD 覆盖 {summary['avg_coverage']:.0%}",
        (
            f"项目召回 recall@3 {summary['recall_at_k']:.0%}｜MRR {summary['mrr']:.2f}"
            if summary.get("retrieval_total")
            else "项目召回：本批样本未提供人工标注，跳过 recall/MRR"
        ),
        "",
    ]
    for case in summary["cases"]:
        status = "PASS" if case["passed"] else "FAIL"
        lines.append(f"[{status}] {case['id']}  score={case['score']}  coverage={case['keyword_coverage']:.0%}")
        for check in case["checks"]:
            if not check["passed"]:
                lines.append(f"  - {check['name']}: {check['detail']}")
        for warning in case["warnings"]:
            lines.append(f"  · {warning}")
    return "\n".join(lines)


__all__ = [
    "load_cases", "resume_text", "evaluate_case", "evaluate_retrieval",
    "run_evaluation", "format_report",
]
