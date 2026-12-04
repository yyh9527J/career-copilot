"""实习/工作经历脚手架：公司+职位 -> 候选工作项（供用户勾选确认）。

这些候选只是「可能做过」，不是既成事实；用户勾选后才进入简历。
"""

from __future__ import annotations

from career_copilot.intent import parse_json_object
from career_copilot.prompts import EXPERIENCE_SCAFFOLD_PROMPT

_POSSIBILITY_RANK = {"high": 3, "medium": 2, "low": 1}


def normalize_scaffold_items(data) -> list[dict]:
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    result = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("text") or "").strip()
        if not text:
            continue
        possibility = str(raw.get("possibility") or "medium").strip().lower()
        if possibility not in _POSSIBILITY_RANK:
            possibility = "medium"
        result.append({
            "text": text[:80],
            "possibility": possibility,
            "reason": str(raw.get("reason") or "").strip()[:120],
        })
    result.sort(key=lambda item: _POSSIBILITY_RANK[item["possibility"]], reverse=True)
    return result[:6]


def scaffold_experience(company: str, role: str, jd: dict | None,
                        profile_text: str = "", llm=None) -> list[dict]:
    """为一段缺描述的实习列出候选工作项；无 LLM / 失败时返回空列表。"""
    if llm is None or not (str(company or "").strip() or str(role or "").strip()):
        return []
    jd = jd or {}
    prompt = EXPERIENCE_SCAFFOLD_PROMPT.format(
        company=str(company or "").strip() or "（未填写）",
        role=str(role or "").strip() or "（未填写）",
        job=str(jd.get("title") or "") + "\n" + "\n".join(
            str(item) for item in (jd.get("requirements") or [])[:6]
        ),
        profile=(profile_text or "")[:3000] or "（未提供）",
    )
    try:
        from langchain_core.messages import HumanMessage

        response = llm.invoke([HumanMessage(content=prompt)])
        parsed = parse_json_object(response)
    except Exception:  # noqa: BLE001 - 脚手架失败不阻塞生成
        return []
    if not parsed:
        return []
    return normalize_scaffold_items(parsed)


__all__ = ["normalize_scaffold_items", "scaffold_experience"]
