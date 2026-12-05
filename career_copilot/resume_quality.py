"""生成后质量闸门：检查 JD 覆盖、量化、重复、空泛职责与结构完整度。"""

from __future__ import annotations

import re
from collections import Counter

from career_copilot.evidence import build_evidence_ledger
from career_copilot.resume_style import audit_style

VAGUE_PATTERNS = (
    "负责了", "参与了", "熟悉", "了解", "具备", "良好的", "较强的",
    "积极", "认真", "沟通能力", "学习能力", "抗压",
)
METRIC_PATTERN = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|ms|s|万|个|条|次|人|倍|小时|分钟|天|周|月|QPS|qps)")


def _text(value) -> str:
    return str(value or "").strip()


def _sections(resume: dict) -> list[dict]:
    return [
        *(resume.get("experience") or []),
        *(resume.get("projects") or []),
    ]


def _normalize(text: str) -> str:
    return re.sub(r"[\s，。；、,.;:：()（）\-]+", "", str(text or "")).lower()


def audit_resume(resume: dict, jd: dict | None = None,
                 profile_text: str = "", project_profiles: list[dict] | None = None,
                 extra_text: str = "") -> dict:
    """返回可展示的质量报告；不修改简历正文。"""
    jd = jd or {}
    sections = _sections(resume)
    all_text = " ".join([
        _text(resume.get("summary")),
        _text(resume.get("self_evaluation")),
        *[str(skill) for skill in resume.get("skills") or []],
        *[
            " ".join([
                _text(item.get("background")),
                *[str(x) for x in item.get("responsibilities") or []],
                *[str(x) for x in item.get("outcomes") or []],
                *[str(x) for x in item.get("bullets") or []],
            ])
            for item in sections
        ],
    ])
    warnings: list[str] = []

    # 1. JD 技能覆盖
    jd_skills = [str(item).strip() for item in jd.get("skills") or [] if str(item).strip()]
    matched = [skill for skill in jd_skills if skill.lower() in all_text.lower()]
    missing = [skill for skill in jd_skills if skill not in matched][:8]
    coverage = round(len(matched) / len(jd_skills), 2) if jd_skills else 1.0
    if jd_skills and coverage < 0.6:
        warnings.append(f"JD 技能覆盖偏低（{len(matched)}/{len(jd_skills)}），缺少：{'、'.join(missing)}")

    # 2. 量化与空泛表达
    outcomes = [
        str(item)
        for item in sections
        for item in item.get("outcomes") or []
    ]
    responsibilities = [
        str(item)
        for item in sections
        for item in item.get("responsibilities") or []
    ]
    metric_count = len(METRIC_PATTERN.findall(" ".join(outcomes + responsibilities)))
    if not metric_count:
        warnings.append("缺少可核验的量化结果；至少给一个耗时、覆盖率、规模或准确率指标")
    vague_count = sum(" ".join(responsibilities).count(word) for word in VAGUE_PATTERNS)
    if len(responsibilities) >= 3 and vague_count >= 3:
        warnings.append("职责里空泛动词偏多，建议用设计/实现/优化/定位等具体动作开头")

    # 3. 重复职责
    normalized = [_normalize(item) for item in responsibilities + outcomes if _normalize(item)]
    duplicates = [text for text, count in Counter(normalized).items() if count > 1]
    if duplicates:
        warnings.append(f"存在 {len(duplicates)} 条重复职责/成果，建议合并")

    # 4. 结构完整度
    if not sections:
        warnings.append("没有有效的经历或项目条目")
    if not resume.get("summary"):
        warnings.append("缺少职业概述")
    if not resume.get("skills") and not resume.get("skill_groups"):
        warnings.append("缺少专业技能")
    for item in resume.get("experience") or []:
        if not _text(item.get("role")) and (
            _text(item.get("company")) or _text(item.get("background"))
        ):
            warnings.append("工作经历缺少职位名，建议补回公司对应的岗位名称")
            break
    for item in sections:
        if len(item.get("responsibilities") or []) > 4:
            warnings.append("单段职责超过 4 条，建议只保留 1–2 条核心亮点，其余简写")
            break

    # 5. 一页可读性（粗估，不替代 PDF 渲染检查）
    total_bullets = len(responsibilities) + len(outcomes)
    if total_bullets > 16:
        warnings.append(f"职责/成果共 {total_bullets} 条，可能超过一页，建议精简到 10–14 条")

    # 6. 真实简历写法约束：技能墙、过度自称、bullet 过长、弱动词开头、自我评价复述
    style = audit_style(resume)
    warnings.extend(style["warnings"][:2])

    # 7. 逐条证据：bullet 能否在用户素材里找到依据
    evidence = build_evidence_ledger(
        resume, profile_text=profile_text, projects=project_profiles,
        extra_text=extra_text,
    ) if profile_text or project_profiles else None
    if evidence:
        warnings.extend(evidence["warnings"][:2])

    score = 100
    score -= min(30, max(0, round((0.6 - coverage) * 50))) if jd_skills else 0
    score -= 12 if not metric_count else 0
    score -= 8 if vague_count >= 3 else 0
    score -= 10 if duplicates else 0
    score -= 10 if not sections else 0
    score -= 8 if total_bullets > 16 else 0
    score -= round((100 - style["style_score"]) * 0.15)
    if evidence:
        score -= round((100 - evidence["score"]) * 0.1)
    score = max(0, min(100, score))

    return {
        "score": score,
        "style_score": style["style_score"],
        "style": style,
        "evidence": evidence,
        "keyword_coverage": coverage,
        "matched_skills": matched,
        "missing_skills": missing,
        "metric_count": metric_count,
        "responsibility_count": len(responsibilities),
        "outcome_count": len(outcomes),
        "warnings": warnings,
    }


__all__ = ["audit_resume"]
