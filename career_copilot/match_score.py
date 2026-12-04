"""岗位与用户背景的结构化匹配评分：纯规则实现，不调用模型。

维度与权重：
- 技术栈覆盖 60%：必备技能占 65%、加分技能占 35%；
  技能出现在项目 tech_stack / features / 代码工作点记 1.0，只在自述里出现记 0.8；
- 城市 15%、薪资 15%：用户没填期望时，这两项从权重中移除，剩余维度归一化；
- 经验 / 学历 10%。

总分 = 100 × 加权和；≥75 推荐、60-74 可投、45-59 谨慎、<45 不建议。
硬条件（只看某城市、低于某薪资不考虑）只在用户明确表达时启用，
且只打标签、给出原因，不在结果里静默过滤。
"""

from __future__ import annotations

import math
import re
from collections import Counter

from career_copilot.matcher import _tokens as _tokenize

BASE_WEIGHTS = {"tech": 0.6, "city": 0.15, "salary": 0.15, "experience": 0.1}
REQUIRED_SKILL_WEIGHT = 0.65
BONUS_SKILL_WEIGHT = 0.35
PROJECT_EVIDENCE = 1.0
PROFILE_EVIDENCE = 0.8
BONUS_MARKERS = ("加分", "优先", "更佳", "plus", "bonus", "了解", "可选", "nice to have")
HARD_MARKERS = ("只看", "只考虑", "必须", "不接受", "不考虑", "硬性", "只接受")
DEGREE_LABELS = {4: "博士", 3: "硕士", 2: "本科", 1: "大专", 0: "高中"}
VERDICT_THRESHOLDS = (
    (75, "recommend", "推荐"),
    (60, "ok", "可投"),
    (45, "cautious", "谨慎"),
    (0, "avoid", "不建议"),
)


def verdict_for(score: int | float) -> tuple[str, str]:
    """按分数返回 (verdict, 中文标签)。"""
    value = float(score or 0)
    for threshold, verdict, label in VERDICT_THRESHOLDS:
        if value >= threshold:
            return verdict, label
    return "avoid", "不建议"


def skill_in_text(skill: str, text: str) -> bool:
    """技能是否出现在文本中：优先按词元精确匹配，避免 Java 命中 JavaScript。"""
    skill = str(skill or "").strip()
    text = str(text or "")
    if not skill or not text:
        return False
    skill_tokens = _tokenize(skill)
    if skill_tokens and skill_tokens <= _tokenize(text):
        return True
    # 带空格的组合技能（如 Spring Boot）按去空格子串再判断一次
    if " " in skill:
        compact_skill = re.sub(r"\s+", "", skill.lower())
        compact_text = re.sub(r"\s+", "", text.lower())
        return bool(compact_skill) and compact_skill in compact_text
    return False


def parse_salary(value: str) -> tuple[float, float] | None:
    """把薪资文本解析为「千元/月」区间；无法判断时返回 None。"""
    text = str(value or "").lower().replace(" ", "").replace("，", ",")
    if not text or "面议" in text or "不限" in text:
        return None
    numbers = [float(item) for item in re.findall(r"\d+(?:\.\d+)?", text)]
    if not numbers:
        return None
    low, high = min(numbers[:2]), max(numbers[:2])
    if "天" in text:
        low, high = low * 22 / 1000, high * 22 / 1000
    elif "年" in text and ("万" in text or "w" in text):
        low, high = low / 12 * 10, high / 12 * 10
    elif "万" in text or "w" in text:
        low, high = low * 10, high * 10
    elif "元" in text and "千" not in text and "k" not in text:
        low, high = low / 1000, high / 1000
    return (low, high)


def parse_years(value: str) -> tuple[float, float] | None:
    """解析经验要求文本为 (最低年限, 最高年限)。"""
    text = str(value or "").strip()
    if not text:
        return None
    if re.search(r"应届|在校|实习|不限|无经验", text):
        return (0.0, 0.0)
    match = re.search(r"(\d+(?:\.\d+)?)\s*[-~至到]\s*(\d+(?:\.\d+)?)\s*年", text)
    if match:
        return (float(match.group(1)), float(match.group(2)))
    match = re.search(r"(\d+(?:\.\d+)?)\s*年以上", text)
    if match:
        return (float(match.group(1)), 99.0)
    match = re.search(r"(\d+(?:\.\d+)?)\s*年以内", text)
    if match:
        return (0.0, float(match.group(1)))
    match = re.search(r"(\d+(?:\.\d+)?)\s*年", text)
    if match:
        value = float(match.group(1))
        return (value, value)
    return None


def degree_rank(value: str) -> int:
    """学历文本 → 等级；无法判断返回 -1。"""
    text = str(value or "")
    for keyword, rank in (("博士", 4), ("硕士", 3), ("研究生", 3),
                          ("本科", 2), ("大专", 1), ("专科", 1), ("高中", 0)):
        if keyword in text:
            return rank
    return -1


def best_degree(profile_fields: dict | None) -> int:
    """从结构化教育经历里取最高学历等级。"""
    ranks = [
        degree_rank(str(item.get("degree") or ""))
        for item in (profile_fields or {}).get("education") or []
        if isinstance(item, dict)
    ]
    valid = [rank for rank in ranks if rank >= 0]
    return max(valid) if valid else -1


def years_from_periods(experiences: list[dict] | None) -> float:
    """按经历时间段累计工作年限（月数/12），解析不了的不计入。"""
    total = 0.0
    pattern = re.compile(
        r"(\d{4})[.\-/年]?(\d{1,2})?\s*[-~至到—]\s*(\d{4})[.\-/年]?(\d{1,2})?"
    )
    for item in experiences or []:
        if not isinstance(item, dict):
            continue
        match = pattern.search(str(item.get("period") or ""))
        if not match:
            continue
        year1, month1 = int(match.group(1)), int(match.group(2) or 1)
        year2, month2 = int(match.group(3)), int(match.group(4) or 1)
        months = (year2 - year1) * 12 + (month2 - month1)
        if months > 0:
            total += months / 12
    return round(min(total, 30.0), 1)


def detect_hard_filters(text: str) -> bool:
    """用户是否明确表达了硬条件（只看 / 必须 / 不接受…）。"""
    value = str(text or "")
    return any(marker in value for marker in HARD_MARKERS)


def _jd_text(jd: dict) -> str:
    parts = [str(jd.get("title") or "")]
    parts += [str(item) for item in jd.get("responsibilities") or []]
    parts += [str(item) for item in jd.get("requirements") or []]
    parts += [str(item) for item in jd.get("skills") or []]
    return "\n".join(parts)


def _skill_kind(skill: str, jd_text: str) -> str:
    """判断技能是必备还是加分：出现「加分/优先/了解」语境视为加分。"""
    target = str(skill or "").strip().lower()
    text = jd_text.lower()
    if not target:
        return "required"
    if re.fullmatch(r"[a-z0-9+#. ]+", target):
        pattern = r"(?<![a-z0-9])" + re.escape(target) + r"(?![a-z0-9])"
    else:
        pattern = re.escape(target)
    positions = [match.start() for match in re.finditer(pattern, text)]
    if not positions:
        return "required"
    for position in positions:
        window = text[max(0, position - 30): position + len(target) + 30]
        if not any(marker in window for marker in BONUS_MARKERS):
            return "required"
    return "bonus"


def _skill_evidence(skill: str, profile_text: str,
                    project_profiles: list[dict] | None) -> float:
    """技能证据：项目里有 1.0，只在自述里有 0.8，都没有 0。"""
    for project in project_profiles or []:
        parts = [str(project.get("one_liner") or "")]
        parts += [str(item) for item in project.get("tech_stack") or []]
        parts += [str(item) for item in project.get("features") or []]
        parts += [str(item) for item in project.get("evidence") or []]
        parts += [
            str(point.get("summary") or "")
            for point in project.get("code_points") or []
            if isinstance(point, dict)
        ]
        if skill_in_text(skill, " ".join(parts)):
            return PROJECT_EVIDENCE
    if skill_in_text(skill, profile_text):
        return PROFILE_EVIDENCE
    return 0.0


def _city_score(jd_city: str, expected: str) -> tuple[float | None, bool | None, str]:
    """城市维度分数、是否满足、原因。未填期望城市时返回 (None, None, "")。"""
    expected = str(expected or "").strip()
    if not expected:
        return None, None, ""
    jd_city = str(jd_city or "").strip()
    if not jd_city:
        return 0.5, None, "岗位未标注城市，城市维度按未知处理"
    expected_parts = [part for part in re.split(r"[/、,，\s]+", expected) if part]
    if any(part in jd_city or jd_city in part for part in expected_parts):
        return 1.0, True, ""
    return 0.0, False, f"城市不匹配：岗位在 {jd_city}，你期望 {expected}"


def _salary_score(jd_salary: str, expected: str) -> tuple[float | None, bool | None, str]:
    """薪资维度分数、是否满足、原因。未填期望薪资时返回 (None, None, "")。"""
    expected_range = parse_salary(expected)
    if expected_range is None:
        return None, None, ""
    jd_range = parse_salary(jd_salary)
    if jd_range is None:
        return 0.5, None, "岗位未标注薪资，薪资维度按未知处理"
    expected_low = expected_range[0]
    jd_high = jd_range[1]
    if jd_high >= expected_low:
        return 1.0, True, ""
    if jd_high >= expected_low * 0.8:
        return 0.6, False, f"薪资略低于期望：岗位 {jd_salary}，期望 {expected}"
    return 0.2, False, f"薪资低于期望：岗位 {jd_salary}，期望 {expected}"


def _experience_score(jd: dict, user_years: float,
                      user_degree: int) -> tuple[float, list[str]]:
    """经验 60% + 学历 40%，返回分数与不匹配原因。"""
    reasons: list[str] = []
    jd_years = parse_years(str(jd.get("experience") or ""))
    if jd_years is None:
        exp_ratio = 0.6
    elif jd_years[0] <= 0:
        exp_ratio = 1.0
    else:
        gap = jd_years[0] - float(user_years or 0)
        if gap <= 0:
            exp_ratio = 1.0
        elif gap <= 1:
            exp_ratio = 0.6
        elif gap <= 2:
            exp_ratio = 0.35
        else:
            exp_ratio = 0.15
        if gap > 1:
            reasons.append(
                f"经验要求 {jd.get('experience')}，你目前约 {user_years:g} 年"
            )

    jd_degree = degree_rank(str(jd.get("education") or ""))
    if jd_degree < 0 or user_degree < 0:
        edu_ratio = 0.6
    elif user_degree >= jd_degree:
        edu_ratio = 1.0
    elif user_degree == jd_degree - 1:
        edu_ratio = 0.5
        reasons.append(
            f"学历要求 {jd.get('education')}，你目前是 {DEGREE_LABELS.get(user_degree, '其他')}"
        )
    else:
        edu_ratio = 0.2
        reasons.append(
            f"学历要求 {jd.get('education')}，你目前是 {DEGREE_LABELS.get(user_degree, '其他')}"
        )
    return 0.6 * exp_ratio + 0.4 * edu_ratio, reasons


def score_match(jd: dict, profile_text: str,
                project_profiles: list[dict] | None = None,
                prefs: dict | None = None) -> dict:
    """计算单个岗位的结构化匹配结果。

    prefs 可包含：city / salary / degree（学历等级）/ years（工作年限）/
    hard_city / hard_salary。硬条件只影响 verdict 与原因，不过滤结果。
    """
    prefs = prefs or {}
    jd_text = _jd_text(jd)
    skills: list[str] = []
    seen: set[str] = set()
    for item in jd.get("skills") or []:
        skill = str(item).strip()
        key = skill.lower()
        if skill and key not in seen:
            seen.add(key)
            skills.append(skill)

    required = [skill for skill in skills if _skill_kind(skill, jd_text) == "required"]
    bonus = [skill for skill in skills if _skill_kind(skill, jd_text) == "bonus"]
    evidence = {
        skill: _skill_evidence(skill, profile_text, project_profiles)
        for skill in skills
    }
    matched = [skill for skill in skills if evidence[skill] > 0]
    missing_required = [skill for skill in required if evidence[skill] == 0]
    missing_bonus = [skill for skill in bonus if evidence[skill] == 0]

    if required and bonus:
        required_cov = sum(evidence[skill] for skill in required) / len(required)
        bonus_cov = sum(evidence[skill] for skill in bonus) / len(bonus)
        tech = REQUIRED_SKILL_WEIGHT * required_cov + BONUS_SKILL_WEIGHT * bonus_cov
    elif required:
        tech = sum(evidence[skill] for skill in required) / len(required)
    elif bonus:
        tech = sum(evidence[skill] for skill in bonus) / len(bonus)
    else:
        tech = 0.5

    city_ratio, city_ok, city_reason = _city_score(
        str(jd.get("city") or ""), str(prefs.get("city") or "")
    )
    salary_ratio, salary_ok, salary_reason = _salary_score(
        str(jd.get("salary") or ""), str(prefs.get("salary") or "")
    )
    exp_ratio, exp_reasons = _experience_score(
        jd, float(prefs.get("years") or 0), int(prefs.get("degree", -1))
    )

    dimensions = {
        "tech": tech,
        "city": city_ratio if city_ratio is not None else 0.5,
        "salary": salary_ratio if salary_ratio is not None else 0.5,
        "experience": exp_ratio,
    }
    weights = dict(BASE_WEIGHTS)
    if city_ratio is None:
        weights.pop("city")
    if salary_ratio is None:
        weights.pop("salary")
    total_weight = sum(weights.values())
    weighted = sum(weights[key] * dimensions[key] for key in weights) / total_weight
    score = int(round(100 * weighted))

    reasons: list[str] = []
    if not skills:
        reasons.append("JD 未识别出明确技能，技能维度按中性计分")
    if missing_required:
        reasons.append("缺少必备技能：" + "、".join(missing_required[:6]))
    if missing_bonus:
        reasons.append("未体现加分技能：" + "、".join(missing_bonus[:6]))
    profile_only = [
        skill for skill in matched if evidence[skill] == PROFILE_EVIDENCE
    ]
    if profile_only:
        reasons.append(
            "以下技能只在自述中出现，缺少项目佐证：" + "、".join(profile_only[:6])
        )
    if tech >= 0.99 and skills and not missing_required:
        reasons.insert(0, f"核心技能全覆盖（{len(matched)}/{len(skills)}）")
    if city_reason:
        reasons.append(city_reason)
    if salary_reason:
        reasons.append(salary_reason)
    reasons.extend(exp_reasons)

    hard_blocked = False
    if prefs.get("hard_city") and city_ok is False:
        hard_blocked = True
        reasons.insert(0, f"硬条件未满足：只看 {prefs.get('city')}")
    if prefs.get("hard_salary") and salary_ok is False:
        hard_blocked = True
        reasons.insert(0, f"硬条件未满足：期望薪资 {prefs.get('salary')} 以上")

    verdict, label = verdict_for(score)
    if hard_blocked:
        verdict, label = "avoid", "不建议"

    return {
        "score": score,
        "verdict": verdict,
        "verdict_label": label,
        "dimensions": {
            key: int(round(value * 100)) for key, value in dimensions.items()
        },
        "tech_coverage": int(round(tech * 100)),
        "matched_skills": matched,
        "missing_skills": missing_required,
        "missing_bonus_skills": missing_bonus,
        "reasons": reasons,
        "notes": reasons,
        "city_ok": city_ok,
        "salary_ok": salary_ok,
        "hard_blocked": hard_blocked,
        "evidence": {skill: round(value, 1) for skill, value in evidence.items()},
    }


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"[^\u4e00-\u9fffa-zA-Z0-9]", "", str(text or "")).lower()
    return {compact[index:index + 2] for index in range(len(compact) - 1)}


def _similar_lines(left: str, right: str) -> bool:
    left_grams, right_grams = _bigrams(left), _bigrams(right)
    if not left_grams or not right_grams:
        return False
    smaller = left_grams if len(left_grams) <= len(right_grams) else right_grams
    return len(left_grams & right_grams) / max(1, len(smaller)) >= 0.5


def _common_lines(groups: list[list[str]], threshold: int, limit: int) -> list[str]:
    """在多份 JD 里挑共性条目：被越多 JD 覆盖越靠前。"""
    candidates: list[tuple[int, int, str]] = []
    for group in groups:
        for line in group or []:
            text = str(line).strip()
            if not text:
                continue
            support = sum(
                1 for other in groups
                if any(_similar_lines(text, str(item)) for item in other or [])
            )
            candidates.append((support, len(text), text))
    ordered = sorted(candidates, key=lambda item: (-item[0], item[1]))
    result: list[str] = []
    seen: list[str] = []
    for support, _length, text in ordered:
        if support < threshold and result:
            continue
        if any(_similar_lines(text, item) for item in seen):
            continue
        seen.append(text)
        result.append(text)
        if len(result) >= limit:
            break
    return result


def build_family_jd(jds: list[dict]) -> dict:
    """由多个 JD 合成「岗位族主简历」的目标画像：取加权共性。"""
    jds = [jd for jd in jds if isinstance(jd, dict)]
    titles = [str(jd.get("title") or "").strip() for jd in jds if jd.get("title")]
    cities = [str(jd.get("city") or "").strip() for jd in jds if jd.get("city")]
    salaries = [str(jd.get("salary") or "").strip() for jd in jds if jd.get("salary")]

    skill_counter: Counter[str] = Counter()
    skill_order: dict[str, str] = {}
    for jd in jds:
        seen: set[str] = set()
        for item in jd.get("skills") or []:
            skill = str(item).strip()
            key = skill.lower()
            if not skill or key in seen:
                continue
            seen.add(key)
            skill_counter[key] += 1
            skill_order.setdefault(key, skill)
    threshold = max(1, math.ceil(len(jds) * 0.6)) if jds else 1
    common_skills = [
        skill_order[key] for key, count in skill_counter.most_common()
        if count >= threshold
    ]
    if not common_skills:
        common_skills = [
            skill_order[key] for key, _count in skill_counter.most_common(8)
        ]

    jd_years = [
        (parse_years(str(jd.get("experience") or "")), str(jd.get("experience") or ""))
        for jd in jds
    ]
    parsed_years = [(item[0], item[1]) for item in jd_years if item[0] is not None]
    experience = ""
    if parsed_years:
        experience = max(parsed_years, key=lambda item: item[0][0])[1]

    degrees = [
        (degree_rank(str(jd.get("education") or "")), str(jd.get("education") or ""))
        for jd in jds
    ]
    parsed_degrees = [(rank, label) for rank, label in degrees if rank >= 0]
    education = ""
    if parsed_degrees:
        education = max(parsed_degrees, key=lambda item: item[0])[1]

    responsibilities = _common_lines(
        [list(jd.get("responsibilities") or []) for jd in jds], threshold, 8
    )
    requirements = _common_lines(
        [list(jd.get("requirements") or []) for jd in jds], threshold, 10
    )

    return {
        "title": Counter(titles).most_common(1)[0][0] if titles else "目标岗位族",
        "company": "",
        "city": Counter(cities).most_common(1)[0][0] if cities else "",
        "salary": Counter(salaries).most_common(1)[0][0] if salaries else "",
        "experience": experience,
        "education": education,
        "skills": common_skills[:12],
        "responsibilities": responsibilities,
        "requirements": requirements,
        "highlights": [],
        "family": {
            "jobs": len(jds),
            "titles": titles,
            "skill_weights": {
                skill_order[key]: count for key, count in skill_counter.most_common()
            },
        },
    }


__all__ = [
    "best_degree",
    "build_family_jd",
    "degree_rank",
    "detect_hard_filters",
    "parse_salary",
    "parse_years",
    "score_match",
    "skill_in_text",
    "verdict_for",
    "years_from_periods",
]
