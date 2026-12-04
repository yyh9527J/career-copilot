"""三无补充：把用户填写的课程项目 / 校园实践 / 自学作品转成简历结构。

这些内容完全来自用户输入，只做结构化整理，不补事实、不编数字。
"""

from __future__ import annotations

import re

_KINDS = {
    "course": "课程项目",
    "campus": "校园实践",
    "self": "自学作品",
}
_SPLIT_RE = re.compile(r"[|｜]")


def _clean(value) -> str:
    return str(value or "").strip().strip(" 　")


def _split_line(line: str) -> tuple[str, str, str, str]:
    parts = [_clean(part) for part in _SPLIT_RE.split(line)]
    parts = [part for part in parts if part]
    if not parts:
        return "", "", "", ""
    if len(parts) == 1:
        return parts[0], "", parts[0], ""
    if len(parts) == 2:
        return parts[0], "", parts[1], ""
    if len(parts) == 3:
        return parts[0], parts[1], parts[2], ""
    return parts[0], parts[1], parts[2], parts[3]


def entries(data: dict | None) -> dict[str, list[dict]]:
    data = data or {}
    result: dict[str, list[dict]] = {"course": [], "campus": [], "self": []}
    for kind, fallback in _KINDS.items():
        raw = data.get(kind)
        lines = [
            _clean(line) for line in str(raw or "").splitlines()
            if _clean(line)
        ][:6]
        for index, line in enumerate(lines, 1):
            name, role, did, outcome = _split_line(line)
            if not name:
                name = f"{fallback}{index}" if len(lines) > 1 else fallback
            bullets = [item for item in (did, outcome) if item]
            if not bullets:
                bullets = [line]
            if kind == "campus":
                result["campus"].append({
                    "company": name,
                    "role": role,
                    "period": "",
                    "bullets": bullets[:3],
                })
            else:
                result[kind].append({
                    "name": name,
                    "role": role,
                    "period": "",
                    "bullets": bullets[:3],
                })
    return result


def to_text(data: dict | None) -> str:
    data = data or {}
    blocks = []
    for kind, title in _KINDS.items():
        raw = str(data.get(kind) or "").strip()
        if raw:
            blocks.append(f"【{title}（用户补充）】\n{raw[:4000]}")
    return "\n\n".join(blocks)


def merge_into_resume(resume: dict, data: dict | None) -> dict:
    """把三无补充并入 projects / experience；同名合并，不覆盖已有内容。"""
    parsed = entries(data)
    projects = list(resume.get("projects") or [])
    experiences = list(resume.get("experience") or [])
    added: list[str] = []

    def merge_project(item: dict) -> None:
        name = str(item.get("name") or "").strip()
        if not name:
            return
        target = next(
            (entry for entry in projects if str(entry.get("name") or "").strip() == name),
            None,
        )
        if target is None:
            projects.append(item)
            added.append(name)
            return
        bullets = list(target.get("bullets") or [])
        for bullet in item.get("bullets") or []:
            if bullet not in bullets:
                bullets.append(bullet)
        target["bullets"] = bullets[:6]

    def merge_experience(item: dict) -> None:
        company = str(item.get("company") or "").strip()
        if not company:
            return
        target = next(
            (entry for entry in experiences if str(entry.get("company") or "").strip() == company),
            None,
        )
        if target is None:
            experiences.append(item)
            added.append(company)
            return
        bullets = list(target.get("bullets") or [])
        for bullet in item.get("bullets") or []:
            if bullet not in bullets:
                bullets.append(bullet)
        target["bullets"] = bullets[:6]

    for item in parsed["course"] + parsed["self"]:
        merge_project(item)
    for item in parsed["campus"]:
        merge_experience(item)

    if not added:
        return resume
    resume["projects"] = projects[:8]
    resume["experience"] = experiences[:8]
    warnings = list(resume.get("warnings") or [])
    warnings.append(
        "已把补充的课程项目/校园实践/自学作品写入简历："
        + "、".join(dict.fromkeys(added)) + "；请核对措辞与事实。"
    )
    resume["warnings"] = list(dict.fromkeys(warnings))
    return resume


__all__ = ["entries", "merge_into_resume", "to_text"]
