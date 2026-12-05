"""简历写作风格审计：从真实简历样本中提炼的可执行约束。

这里不判断事实真假，只检查“写法是否像一份可读、可投递的简历”：
技能墙、过度自称、bullet 过长、弱动词开头、自我评价复述等。
"""

from __future__ import annotations

import re
from statistics import mean

WEAK_STARTS = ("负责了", "负责", "参与", "协助", "配合", "帮助", "跟进")
FIRST_PERSON = ("我", "本人")
CLAIM_WORDS = ("精通", "熟练掌握", "深入了解")
METRIC_PATTERN = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|ms|s|万|个|条|次|人|倍|小时|分钟|天|周|月|QPS|qps|k|K|\+)"
)


def _text(value) -> str:
    return str(value or "").strip()


def _sections(resume: dict) -> list[dict]:
    return [*(resume.get("experience") or []), *(resume.get("projects") or [])]


def _values(value) -> list:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _bullets(resume: dict) -> list[str]:
    result: list[str] = []
    for item in _sections(resume):
        for key in ("responsibilities", "outcomes", "bullets"):
            for value in _values(item.get(key)):
                text = _text(value)
                if text:
                    result.append(text)
    return result


def _skill_items(resume: dict) -> list[str]:
    groups = resume.get("skill_groups") or []
    if groups:
        items: list[str] = []
        for group in groups:
            if isinstance(group, str):
                text = _text(group)
                if text:
                    items.append(text)
                continue
            if not isinstance(group, dict):
                continue
            for value in _values(group.get("items")):
                text = _text(value)
                if text:
                    items.append(text)
        if items:
            return items
    return [_text(item) for item in _values(resume.get("skills")) if _text(item)]


def _bigrams(text: str) -> set[str]:
    clean = re.sub(r"[\s，。；、,.;:：()（）\-]+", "", text or "").lower()
    return {clean[index:index + 2] for index in range(max(0, len(clean) - 1))}


def _similarity(left: str, right: str) -> float:
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def audit_style(resume: dict) -> dict:
    """返回 0-100 的写作风格分和可解释告警；不修改简历。"""
    bullets = _bullets(resume)
    skill_items = _skill_items(resume)
    groups = resume.get("skill_groups") or []
    all_text = " ".join([
        _text(resume.get("summary")),
        _text(resume.get("self_evaluation")),
        *skill_items,
        *bullets,
    ])
    lengths = [len(item) for item in bullets]
    weak_starts = sum(1 for item in bullets if item.startswith(WEAK_STARTS))
    first_person = sum(all_text.count(word) for word in FIRST_PERSON)
    metrics = len(METRIC_PATTERN.findall(" ".join(bullets)))
    claims = {word: all_text.count(word) for word in CLAIM_WORDS}
    summary = _text(resume.get("summary"))
    self_eval = _text(resume.get("self_evaluation"))
    overlap = _similarity(summary, self_eval) if summary and self_eval else 0.0

    warnings: list[str] = []
    score = 100
    if len(skill_items) > 24 or len(groups) > 4:
        warnings.append(
            f"技能栏偏长（{len(groups)} 组 / {len(skill_items)} 项）；真实简历通常 2–4 组、每组 3–6 项"
        )
        score -= 12
    if claims["精通"] > 1 or claims["熟练掌握"] > 2:
        warnings.append(
            f"“精通/熟练掌握”出现 {claims['精通'] + claims['熟练掌握']} 次；无证据的强断言会被面试追问"
        )
        score -= 8
    if lengths and max(lengths) > 100:
        warnings.append(f"最长 bullet {max(lengths)} 字；单条建议控制在 30–80 字，最多 100 字")
        score -= 8
    if lengths and mean(lengths) > 90:
        warnings.append(f"bullet 平均 {mean(lengths):.0f} 字，信息密度过高，HR 6 秒内抓不到重点")
        score -= 6
    if bullets and weak_starts / len(bullets) > 0.4:
        warnings.append(
            f"{weak_starts}/{len(bullets)} 条 bullet 以“负责/参与/协助”开头；改成设计、实现、优化、定位等动作"
        )
        score -= 8
    if first_person:
        warnings.append("正文出现第一人称“我/本人”；简历默认省略主语")
        score -= 5
    if not metrics:
        warnings.append("没有任何可核验数字；至少给一个规模、耗时、覆盖率或准确率")
        score -= 8
    if len(bullets) > 14:
        warnings.append(f"职责/成果共 {len(bullets)} 条；建议压到 10–14 条，避免一页过密")
        score -= 6
    if overlap >= 0.5:
        warnings.append("自我评价与职业概述高度重复；二者只保留一个重点")
        score -= 5

    return {
        "style_score": max(0, min(100, score)),
        "skill_group_count": len(groups),
        "skill_item_count": len(skill_items),
        "bullet_count": len(bullets),
        "avg_bullet_chars": round(mean(lengths), 1) if lengths else 0,
        "max_bullet_chars": max(lengths) if lengths else 0,
        "weak_start_count": weak_starts,
        "first_person_count": first_person,
        "metric_count": metrics,
        "claim_counts": claims,
        "summary_self_eval_overlap": round(overlap, 2),
        "warnings": warnings,
    }


__all__ = ["audit_style"]
