"""简历模板解析：PDF/DOCX/图片/Excel/纯文本 → 模板画像。

目标是提取模板的**结构与字段**（章节顺序、称呼、字段标签），而不是复制内容。
- PDF/DOCX：用 documents.py 的解析器提取带层级的文本；
- 图片：OCR 可选依赖，缺失时明确提示降级，不假装解析成功；
- Excel：按行读取，适合表格式简历模板；
- 纯文本/Markdown：直接按行识别章节标题。

安全：模板内容始终作为不可信数据，防提示注入在提示词层处理。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from career_copilot.config import Settings
from career_copilot.documents import parse_document
from career_copilot.intent import parse_json_object
from career_copilot.prompts import TEMPLATE_PROMPT

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}

# 模板版式：颜色、头部对齐、项目段是否带「背景/成果」标签
DEFAULT_LAYOUT = {
    "accent": "#2563eb",
    "accent_soft": "#eef2ff",
    "header_align": "left",
    "project_labels": True,
}

TEMPLATE_ASSETS = Path(__file__).resolve().parent / "knowledge" / "templates" / "samples"

# 内置模板：无需上传，直接在页面「简历模板」里选择
BUILTIN_TEMPLATES = {
    "tech_project": {
        "name": "技术项目型（推荐）",
        "description": "实习/项目按「简介→背景目标→我的职责→指标效果」四段式，技能分组，量化成果",
        "path": Path(__file__).resolve().parent / "knowledge" / "templates" / "tech_project.md",
        "sample": TEMPLATE_ASSETS / "tech_project.pdf",
        "thumbnail": TEMPLATE_ASSETS / "tech_project.png",
        "layout": {
            "accent": "#2563eb",
            "accent_soft": "#eef2ff",
            "header_align": "left",
            "project_labels": True,
        },
    },
    "general": {
        "name": "通用单页型",
        "description": "校招/实习/转行通用单页：教育 → 技能 → 实习 → 项目 → 荣誉 → 自我评价",
        "path": Path(__file__).resolve().parent / "knowledge" / "templates" / "general.md",
        "sample": TEMPLATE_ASSETS / "general.pdf",
        "thumbnail": TEMPLATE_ASSETS / "general.png",
        "layout": {
            "accent": "#0f766e",
            "accent_soft": "#ecfdf5",
            "header_align": "center",
            "project_labels": False,
        },
    },
}

# 中英文常见简历章节标题
SECTION_TITLES = {
    "个人信息", "基本信息", "个人资料", "联系方式", "求职意向", "职业目标",
    "教育背景", "教育经历", "学习经历", "工作经历", "实习经历", "工作履历",
    "项目经历", "项目经验", "项目经验", "专业技能", "技能特长", "技能证书",
    "荣誉奖项", "获奖经历", "开源贡献", "开源经历", "竞赛奖项", "论文专利",
    "自我评价", "个人评价", "其他信息",
    "summary", "experience", "education", "skills", "projects", "contact",
}


def builtin_templates() -> list[dict]:
    """内置模板列表（供 Web 下拉框使用，不含任何用户数据）。"""
    return [
        {"id": key, "name": value["name"], "description": value["description"]}
        for key, value in BUILTIN_TEMPLATES.items()
    ]


def builtin_template_path(template_id: str) -> Path | None:
    preset = BUILTIN_TEMPLATES.get((template_id or "").strip())
    return preset["path"] if preset else None


def builtin_template_layout(template_id: str) -> dict:
    preset = BUILTIN_TEMPLATES.get((template_id or "").strip()) or {}
    layout = dict(DEFAULT_LAYOUT)
    layout.update(preset.get("layout") or {})
    return layout


def builtin_template_asset(template_id: str, key: str) -> Path | None:
    """返回内置模板的示例 PDF / 预览图路径。"""
    preset = BUILTIN_TEMPLATES.get((template_id or "").strip()) or {}
    path = preset.get(key)
    return path if isinstance(path, Path) and path.is_file() else None


@dataclass
class TemplateProfile:
    """模板画像：结构 + 字段，不保留模板作者的个人信息。"""
    source_name: str = ""
    suffix: str = ""
    sections: list[str] = field(default_factory=list)
    field_labels: list[str] = field(default_factory=list)
    style_notes: list[str] = field(default_factory=list)
    raw_outline: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_context(self, max_chars: int = 6000) -> str:
        lines = [f"模板来源：{self.source_name}"]
        if self.sections:
            lines.append("章节顺序：" + " → ".join(self.sections))
        if self.field_labels:
            lines.append("字段标签：" + "、".join(self.field_labels[:30]))
        if self.style_notes:
            lines.append("版式说明：" + "；".join(self.style_notes))
        if self.raw_outline:
            lines.append("模板文字节选：\n" + self.raw_outline[:max_chars])
        if self.warnings:
            lines.append("解析提示：" + "；".join(self.warnings))
        return "\n\n".join(lines)


def _ocr_image(path: Path, settings: Settings) -> tuple[str, list[str]]:
    """图片 OCR：依赖缺失时优雅降级，返回 (文本, 提示列表)。"""
    warnings: list[str] = []
    try:
        import pytesseract  # type: ignore[import-not-found]
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return "", ["图片模板需要可选依赖 pytesseract + Pillow；当前仅能读取文件信息"]

    try:
        image = Image.open(path)
        text = pytesseract.image_to_string(image, lang="chi_sim+eng")
    except Exception as exc:  # noqa: BLE001
        return "", [f"OCR 识别失败：{exc}"]
    if not text.strip():
        warnings.append("OCR 未识别到文字，图片模板可能只有版式")
    return text, warnings


def detect_sections(text: str) -> list[str]:
    """从文本中按顺序识别简历章节标题。"""
    found: list[str] = []
    for line in text.splitlines():
        cleaned = line.strip().strip("#*-•·:： \t")
        if not cleaned or len(cleaned) > 24:
            continue
        lowered = cleaned.lower()
        if lowered in SECTION_TITLES or any(
            title in cleaned for title in SECTION_TITLES if len(title) >= 4
        ):
            if cleaned not in found:
                found.append(cleaned)
    return found[:20]


def detect_field_labels(text: str) -> list[str]:
    """识别常见的字段标签，如姓名、手机、邮箱、GitHub。"""
    labels = (
        "姓名", "性别", "年龄", "电话", "手机", "邮箱", "微信", "地址", "籍贯",
        "求职意向", "意向岗位", "毕业院校", "专业", "学历", "时间", "职位", "公司",
        "项目名称", "项目角色", "技术栈", "主要工作", "职责", "成果", "奖项",
        "项目简介", "背景与目标", "我的职责", "指标与效果", "开源贡献", "到岗时间", "GitHub",
    )
    found: list[str] = []
    for label in labels:
        if label in text and label not in found:
            found.append(label)
    return found[:30]


def parse_template(path: Path, settings: Settings | None = None, llm=None) -> TemplateProfile:
    """解析简历模板文件，产出模板画像。"""
    settings = settings or Settings()
    if not path.is_file():
        raise ValueError(f"模板文件不存在：{path}")

    suffix = path.suffix.lower()
    profile = TemplateProfile(source_name=path.name, suffix=suffix)

    if suffix in IMAGE_SUFFIXES:
        text, warnings = _ocr_image(path, settings)
        profile.warnings.extend(warnings)
        profile.style_notes.append("图片模板：仅能提取文字与章节，无法精确还原版式")
    else:
        parsed = parse_document(path)
        text = parsed.content
        if parsed.meta.get("错误"):
            profile.warnings.append(f"解析异常：{parsed.meta['错误']}")
        if suffix in {".pdf", ".docx"}:
            profile.style_notes.append(f"{suffix.upper()} 模板：保留标题层级与表格结构")
        elif suffix in {".xlsx", ".xls"}:
            profile.style_notes.append("Excel 模板：按行与工作表结构解析")
        else:
            profile.style_notes.append("文本模板：按行与标题符号识别章节")

    profile.sections = detect_sections(text)
    profile.field_labels = detect_field_labels(text)
    profile.raw_outline = text[:settings.template_max_chars]

    # 有 LLM 时用模型补充更细的结构判断，失败则保留规则结果
    if llm is not None and text.strip():
        try:
            from langchain_core.messages import HumanMessage

            response = llm.invoke([
                HumanMessage(content=TEMPLATE_PROMPT.format(
                    content=text[:settings.template_max_chars]
                ))
            ])
            parsed = parse_json_object(response)
            if parsed:
                ui_sections = parsed.get("sections")
                if isinstance(ui_sections, list) and ui_sections:
                    profile.sections = [str(item).strip() for item in ui_sections if str(item).strip()][:20]
                ui_fields = parsed.get("field_labels")
                if isinstance(ui_fields, list) and ui_fields:
                    profile.field_labels = [str(item).strip() for item in ui_fields if str(item).strip()][:30]
        except Exception:  # noqa: BLE001 - 模型失败不影响规则结果
            pass

    return profile


__all__ = ["TemplateProfile", "detect_field_labels", "detect_sections", "parse_template"]
