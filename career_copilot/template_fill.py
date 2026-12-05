"""DOCX 模板填充：保留用户上传模板的原有版式，只替换 Jinja 占位符。"""

from __future__ import annotations

from pathlib import Path

from career_copilot.exporters import _contact_text, _intent_text


def template_has_placeholders(path: Path) -> bool:
    """检测 DOCX 是否包含 docxtpl/Jinja 占位符。"""
    try:
        from docx import Document

        document = Document(path)
        chunks = [p.text for p in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    chunks.append(cell.text)
        text = "\n".join(chunks)
        return "{{" in text or "{%" in text
    except Exception:  # noqa: BLE001
        return False


def fill_docx_template(template_path: Path, output_path: Path, resume: dict,
                       jd: dict | None = None, name: str = "",
                       contact: dict | None = None,
                       intent: dict | None = None) -> tuple[bool, str]:
    """用 docxtpl 填充模板；成功返回 (True, "")，失败返回 (False, 原因)。"""
    try:
        from docxtpl import DocxTemplate
    except ImportError:
        return False, "未安装 docxtpl"
    if not template_has_placeholders(template_path):
        return False, "模板没有 Jinja 占位符"
    jd = jd or {}
    context = {
        "name": name,
        "contact": dict(contact or {}),
        "contact_text": _contact_text(contact),
        "intent": dict(intent or {}),
        "intent_text": _intent_text(jd, intent),
        "summary": str(resume.get("summary") or ""),
        "self_evaluation": str(resume.get("self_evaluation") or ""),
        "skills": list(resume.get("skills") or []),
        "skill_groups": list(resume.get("skill_groups") or []),
        "education": list(resume.get("education") or []),
        "experience": list(resume.get("experience") or []),
        "projects": list(resume.get("projects") or []),
        "awards": list(resume.get("awards") or []),
        "courses": list(resume.get("courses") or []),
        "extra_sections": list(resume.get("extra_sections") or []),
        "jd": dict(jd),
    }
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        document = DocxTemplate(str(template_path))
        document.render(context)
        document.save(str(output_path))
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


__all__ = ["fill_docx_template", "template_has_placeholders"]
