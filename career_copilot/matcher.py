"""用户背景与岗位 JD 的匹配分析：纯规则实现，不依赖模型。

匹配度是"简历关键词对齐"的辅助信号，不给用户下结论性判断。
 """

from __future__ import annotations

import re

from career_copilot.utils import clean_text

# 常见技能别名 -> 标准名，用于跨写法的匹配
SKILL_ALIASES = {
    "py": "python", "js": "javascript", "ts": "typescript",
    "golang": "go", "nodejs": "node.js", "k8s": "kubernetes",
    "ml": "机器学习", "dl": "深度学习", "db": "数据库",
}


def _tokens(text: str) -> set[str]:
    text = clean_text(text).lower()
    parts = re.findall(r"[a-z0-9+#.]{2,}|[\u4e00-\u9fa5]{2,6}", text)
    result = set(parts)
    for token in list(result):
        alias = SKILL_ALIASES.get(token)
        if alias:
            result.add(alias)
    return result


def match_profile(profile_text: str, jd: dict) -> dict:
    """计算单个岗位与用户背景的匹配度。

    返回：
    - score: 0-100 的匹配分
    - matched_skills: 用户背景中出现的 JD 技能
    - missing_skills: JD 要求但用户背景没提到的技能
    - keyword_hits: 命中的其他关键词
    - matched_responsibilities: 用户背景里覆盖的职责描述（供简历生成参考）
    - notes: 提示文本
    """
    profile_tokens = _tokens(profile_text)
    jd_skills = [str(s).strip() for s in jd.get("skills", []) if str(s).strip()]
    matched: list[str] = []
    missing: list[str] = []
    for skill in jd_skills:
        skill_tokens = _tokens(skill)
        if skill_tokens & profile_tokens or skill.lower() in profile_text.lower():
            matched.append(skill)
        else:
            missing.append(skill)

    jd_text = " ".join(
        [str(jd.get("title") or "")]
        + [str(x) for x in jd.get("responsibilities", [])]
        + [str(x) for x in jd.get("requirements", [])]
    )
    jd_tokens = _tokens(jd_text)
    keyword_hits = sorted(profile_tokens & jd_tokens)

    # 技能命中占 70%，文本关键词覆盖占 30%
    skill_ratio = len(matched) / len(jd_skills) if jd_skills else 0.0
    keyword_ratio = len(keyword_hits) / len(jd_tokens) if jd_tokens else 0.0
    score = round(100 * (0.7 * skill_ratio + 0.3 * min(keyword_ratio, 1.0)))

    covered = [
        str(item) for item in jd.get("responsibilities", [])
        if _tokens(str(item)) & profile_tokens
    ]

    notes: list[str] = []
    if not jd_skills:
        notes.append("JD 未识别出明确技能关键词，匹配分仅供参考")
    if missing:
        notes.append(f"缺失技能：{', '.join(missing[:8])}")
    if score < 40:
        notes.append("匹配度较低，建议优先补充 JD 要求的核心技能或相关经历")

    return {
        "job_title": str(jd.get("title") or ""),
        "url": str(jd.get("url") or ""),
        "score": score,
        "matched_skills": matched,
        "missing_skills": missing,
        "keyword_hits": keyword_hits[:20],
        "matched_responsibilities": covered[:5],
        "notes": notes,
    }


def rank_matches(profile_text: str, jds: list[dict]) -> list[dict]:
    """对多个岗位做匹配分析并按分数降序排列。"""
    results = [match_profile(profile_text, jd) for jd in jds]
    return sorted(results, key=lambda item: item["score"], reverse=True)


__all__ = ["match_profile", "rank_matches"]
