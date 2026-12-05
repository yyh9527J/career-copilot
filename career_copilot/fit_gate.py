"""岗位适配门禁：把匹配分翻译成「能不能投」的可执行结论。

匹配分回答“像不像”，门禁回答“现在值不值得为它生成定向简历”。两者分开，
避免岗位分数低却仍然生成一份看起来很漂亮、实际投不中的简历。

门禁不修改匹配分，也不替代用户决策；它只提供：
- 结论：适合投 / 可投 / 谨慎投 / 不建议投；
- 逐项条件：技能覆盖、硬条件、经验学历、城市薪资；
- 下一步动作：补什么、换什么岗位、是否可以直接生成。

硬条件（城市/薪资）和明显不匹配的岗位默认不能直接生成简历，用户仍可通过
``force=True`` 明确覆盖，但接口会保留一条警告，避免系统替用户“假装匹配”。
"""

from __future__ import annotations

from typing import Any

FIT_LABELS = {
    "good": "适合投",
    "possible": "可投",
    "stretch": "谨慎投",
    "blocked": "不建议投",
}
FIT_ORDER = ("good", "possible", "stretch", "blocked")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _requirements(match: dict, jd: dict | None = None) -> list[dict]:
    """把匹配维度拆成用户能看懂的条件清单。"""
    jd = jd or {}
    dimensions = match.get("dimensions") or {}
    tech = _int(match.get("tech_coverage"), _int(dimensions.get("tech")))
    missing = [str(item) for item in match.get("missing_skills") or [] if str(item)]
    hard_blocked = bool(match.get("hard_blocked"))
    items: list[dict] = [
        {
            "key": "skills",
            "label": "技能覆盖",
            "met": tech >= 55,
            "detail": (
                f"技术覆盖 {tech}%"
                + (f"；还缺 {'、'.join(missing[:5])}" if missing else "；核心技能已覆盖")
            ),
        },
        {
            "key": "hard",
            "label": "硬条件",
            "met": not hard_blocked,
            "detail": (
                "城市/薪资等硬条件未满足"
                if hard_blocked
                else "没有发现明确冲突"
            ),
        },
        {
            "key": "experience",
            "label": "经验与学历",
            "met": _int(dimensions.get("experience")) >= 50,
            "detail": (
                f"经验学历维度 {_int(dimensions.get('experience'))} 分"
                if dimensions
                else "JD 未提供足够经验/学历信息"
            ),
        },
    ]
    for key, label in (("city", "城市"), ("salary", "薪资")):
        if key not in dimensions:
            continue
        value = _int(dimensions.get(key))
        ok = match.get(f"{key}_ok")
        items.append({
            "key": key,
            "label": label,
            "met": bool(ok) if ok is not None else value >= 50,
            "detail": f"{label}维度 {value} 分" + ("" if ok is not False else "；不满足"),
        })
    return items


def assess_fit(match: dict | None, jd: dict | None = None) -> dict:
    """返回门禁结论、条件、原因和下一步建议。

    参数都允许为空：缺失时按「未知」处理，不做过度承诺。
    """
    match = match or {}
    jd = jd or {}
    score = _int(match.get("score"))
    dimensions = match.get("dimensions") or {}
    tech = _int(match.get("tech_coverage"), _int(dimensions.get("tech")))
    missing = [str(item) for item in match.get("missing_skills") or [] if str(item)]
    hard_blocked = bool(match.get("hard_blocked"))
    jd_has_content = bool(
        jd.get("requirements") or jd.get("skills") or jd.get("responsibilities")
        or jd.get("description") or jd.get("summary")
    )
    is_demo = "cc_demo" in str(jd.get("url") or "")

    if not jd_has_content or is_demo:
        # 演示源或正文抓取失败时，不能仅凭空 JD 判“不建议投”
        status = "possible"
    elif hard_blocked:
        status = "blocked"
    elif score <= 34 or (tech and tech < 20):
        status = "blocked"
    elif score <= 49 or (tech and tech < 35):
        status = "stretch"
    elif score >= 65 and tech >= 55:
        status = "good"
    else:
        status = "possible"

    requirements = _requirements(match, jd)
    actions: list[str] = []
    if status == "blocked":
        actions.append("先换一个技能更接近的岗位，或用最低匹配分过滤掉它")
    if missing:
        actions.append("补齐高频缺口：" + "、".join(missing[:5]))
    if tech and tech < 55:
        actions.append("把项目里的真实产出改写成该岗位能看懂的技术证据，不要只列技能名")
    if hard_blocked:
        actions.append("如果城市/薪资不可调整，建议直接跳过，避免无效投递")
    if not actions:
        actions.append("可以生成定向简历；投递前核对每一项事实和数字")

    reasons = [str(item) for item in match.get("reasons") or [] if str(item)]
    summary = (
        f"{FIT_LABELS[status]}｜匹配 {score} 分，技术覆盖 {tech}%"
        + (f"；缺少 {len(missing)} 项必备技能" if missing else "")
    )
    return {
        "status": status,
        "label": FIT_LABELS[status],
        "score": score,
        "tech_coverage": tech,
        "can_generate": status != "blocked",
        "force_required": status == "blocked",
        "missing_skills": missing,
        "requirements": requirements,
        "reasons": reasons[:6],
        "actions": actions[:5],
        "summary": summary,
        "hard_blocked": hard_blocked,
    }


def gate_allows(gate: dict | None, force: bool = False) -> tuple[bool, str]:
    """生成前检查；返回 (是否允许, 拒绝原因)。"""
    gate = gate or {}
    if force or gate.get("can_generate", True):
        return True, ""
    return False, (
        f"该岗位「{gate.get('label') or '不建议投'}」（匹配 {gate.get('score', 0)} 分，"
        f"技术覆盖 {gate.get('tech_coverage', 0)}%）。"
        "先换更匹配的岗位，或确认要强制生成时不带过滤条件重试。"
    )


__all__ = ["FIT_LABELS", "FIT_ORDER", "assess_fit", "gate_allows"]
