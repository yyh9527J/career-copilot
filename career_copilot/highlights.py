"""简历亮点挖掘：基于项目客观画像 + 目标 JD + 用户已陈述经历，
产出专业化、按相关性排序的亮点建议，供用户确认后注入简历生成。

红线（包装 ≠ 欺骗）：只重组 / 专业化表达已有事实，不编造新事实；
低置信度标注 needs_verify，必须由用户核实后才进入简历正文。
"""

from __future__ import annotations

from career_copilot.clarify import answers_to_text
from career_copilot.intent import parse_json_object
from career_copilot.project import project_profile_to_text
from career_copilot.prompts import HIGHLIGHTS_PROMPT
from career_copilot.resume_knowledge import load_resume_knowledge

_CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1}


def _projects_indexed_text(projects: list[dict],
                           confirmed_names: set[str] | None = None) -> str:
    confirmed_names = {name for name in (confirmed_names or set()) if name}
    blocks = []
    for idx, profile in enumerate(projects or []):
        name = str(profile.get("name") or "").strip()
        blocks.append(
            f"[项目 {idx}]\n"
            f"{project_profile_to_text(profile, confirmed=name in confirmed_names)}"
        )
    return "\n\n".join(blocks) or "（未提供项目素材）"


def _experiences_text(experiences) -> str:
    """把经历骨架序列化，标出缺描述的经历（脚手架触发点）。"""
    if not isinstance(experiences, list):
        return ""
    lines = []
    for idx, exp in enumerate(experiences):
        if not isinstance(exp, dict):
            continue
        company = str(exp.get("company") or "").strip()
        role = str(exp.get("role") or "").strip()
        period = str(exp.get("period") or "").strip()
        desc = str(exp.get("description") or "").strip()
        head = f"[{idx}] {company} · {role}（{period}）"
        if desc:
            lines.append(f"{head}\n  做了什么：{desc}")
        else:
            lines.append(f"{head}\n  做了什么：（未提供，可生成职责模板供用户确认）")
    return "\n".join(lines) or "（无经历）"


def _format_job(jd: dict) -> str:
    lines = [f"岗位：{jd.get('title', '')}"]
    if jd.get("company"):
        lines.append(f"公司：{jd['company']}")
    if jd.get("skills"):
        lines.append("技能：" + "、".join(str(s) for s in jd["skills"]))
    if jd.get("requirements"):
        lines.append("要求：" + "；".join(str(r) for r in jd["requirements"][:8]))
    if jd.get("responsibilities"):
        lines.append("职责：" + "；".join(str(r) for r in jd["responsibilities"][:6]))
    return "\n".join(line for line in lines if line.split("：", 1)[-1])


def normalize_highlights(data) -> list[dict]:
    """归一化亮点建议：字段清洗 + 按相关性/置信度排序 + 截断。"""
    items = data.get("highlights") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    result = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("text") or "").strip()
        if not text:
            continue
        confidence = str(raw.get("confidence") or "medium").strip().lower()
        if confidence not in _CONFIDENCE_RANK:
            confidence = "medium"
        try:
            relevance = float(raw.get("relevance") or 0)
        except (TypeError, ValueError):
            relevance = 0.0
        relevance = max(0.0, min(1.0, relevance))
        scope_index = raw.get("scope_index")
        project_index = raw.get("project_index")
        exp_index = raw.get("exp_index")
        possibility = str(raw.get("possibility") or "").strip().lower()
        if possibility not in {"high", "medium", "low"}:
            possibility = ""
        result.append({
            "scope": str(raw.get("scope") or "").strip(),
            "scope_index": scope_index if isinstance(scope_index, int) else -1,
            "text": text,
            "why": str(raw.get("why") or "").strip(),
            "grounding": str(raw.get("grounding") or "").strip(),
            "confidence": confidence,
            "needs_verify": bool(raw.get("needs_verify")) or confidence == "low",
            "relevance": round(relevance, 3),
            "is_template": bool(raw.get("is_template")),
            "possibility": possibility,
            "placeholder_hint": str(raw.get("placeholder_hint") or "").strip(),
            "project_index": project_index if isinstance(project_index, int) else None,
            "exp_index": exp_index if isinstance(exp_index, int) else None,
        })
    result.sort(
        key=lambda x: (x["relevance"], _CONFIDENCE_RANK[x["confidence"]]),
        reverse=True,
    )
    return result[:12]


def mine_highlights(projects: list[dict] | None, jd: dict | None,
                    profile_text: str = "", answers: dict | None = None,
                    llm=None, experiences=None, attribution=None,
                    knowledge: dict | None = None) -> list[dict]:
    """挖掘亮点建议；无 LLM / 无事实 / 解析失败时返回空列表，不阻塞生成。

    experiences 为 profile_fields.experience（缺描述的经历触发职责模板挖掘）；
    attribution 为用户弹窗确认的归属与描述（可信素材）；
    knowledge 为简历写作知识，其中的包装技巧会用于提升亮点表达。
    """
    projects = projects or []
    jd = jd or {}
    has_facts = (bool(projects) or bool((profile_text or "").strip())
                 or bool(experiences))
    if llm is None or not has_facts:
        return []
    knowledge = knowledge if knowledge is not None else load_resume_knowledge()
    confirmed_names = {
        str(item.get("name") or "").strip()
        for item in (attribution or {}).get("projects") or []
        if isinstance(item, dict)
        and (item.get("all_mine") or str(item.get("description") or "").strip())
    }
    prompt = HIGHLIGHTS_PROMPT.format(
        job=_format_job(jd),
        profile=(profile_text or "")[:8000] or "（用户未提供背景）",
        user_answers=answers_to_text(answers or {}) or "（用户暂未补充）",
        projects=_projects_indexed_text(projects, confirmed_names)[:8000],
        experiences=_experiences_text(experiences)[:3000],
        attribution=attribution_to_text(attribution) or "（未确认归属）",
        packaging=str(knowledge.get("packaging") or "")[:4000]
        or "（未配置包装技巧）",
    )
    try:
        from langchain_core.messages import HumanMessage

        response = llm.invoke([HumanMessage(content=prompt)])
        parsed = parse_json_object(response)
    except Exception:  # noqa: BLE001 - 挖掘失败降级为空，不影响主流程
        return []
    if not parsed:
        return []
    return normalize_highlights(parsed)


def highlights_to_text(confirmed: list[dict] | None) -> str:
    """把用户确认的亮点转成可写入简历的可信素材文本，按 scope 分组。"""
    confirmed = confirmed or []
    groups: dict[str, list[str]] = {}
    for item in confirmed:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        scope = str(item.get("scope") or "其他").strip() or "其他"
        groups.setdefault(scope, []).append(text)
    if not groups:
        return ""
    lines = ["【用户确认的简历亮点（本人已核实，可写入简历）】"]
    for scope, bullets in groups.items():
        lines.append(f"- {scope}：")
        lines.extend(f"  · {bullet}" for bullet in bullets)
    return "\n".join(lines)


def attribution_to_text(attribution) -> str:
    """把用户弹窗确认的归属与描述转成可信素材文本；无内容返回空串。"""
    if not isinstance(attribution, dict):
        return ""
    lines = ["【客户确认的归属与描述（本人决定，可信）】"]
    any_content = False
    for proj in attribution.get("projects") or []:
        if not isinstance(proj, dict):
            continue
        name = str(proj.get("name") or f"项目{proj.get('project_index', '')}").strip()
        if proj.get("all_mine"):
            lines.append(f"- 项目「{name}」：客户确认其中代码工作点全部为本人完成。")
            any_content = True
        desc = str(proj.get("description") or "").strip()
        if desc:
            lines.append(f"  客户描述：{desc}")
            any_content = True
    for exp in attribution.get("experiences") or []:
        if not isinstance(exp, dict):
            continue
        company = str(exp.get("company") or f"经历{exp.get('exp_index', '')}").strip()
        selected = exp.get("selected") or []
        if isinstance(selected, str):
            selected = [selected]
        parts = []
        if selected:
            parts.append("确认做过：" + "；".join(str(s).strip() for s in selected if str(s).strip()))
        desc = str(exp.get("description") or "").strip()
        if desc:
            parts.append(f"客户描述：{desc}")
        if parts:
            lines.append(f"- 经历「{company}」：" + "；".join(parts))
            any_content = True
    return "\n".join(lines) if any_content else ""


__all__ = ["attribution_to_text", "highlights_to_text", "mine_highlights", "normalize_highlights"]
