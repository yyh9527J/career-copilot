"""导出器：岗位报告与定制简历的多格式落盘。

格式：CSV / JSON / Markdown / XLSX（岗位），Markdown / DOCX / JSON / PDF（简历）。
所有导出都做了目录创建与路径白名单，避免写到项目外。
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from career_copilot.analysis import build_analysis_rows, extract_skills, summarize
from career_copilot.company_brand import brand_for, brand_palette
from career_copilot.resume import resume_plain_text
from career_copilot.style_profiles import select_style_profile
from career_copilot.utils import now_text

RESULT_COLUMNS = [
    "source", "external_id", "category", "query", "title", "url", "source_link",
    "site_name", "site_domain", "site_label", "site_tier", "is_trusted",
    "snippet", "summary", "published_at", "fetched_at", "relevance_score",
    "display_url", "cached_page_url", "last_crawled_at", "language",
]

REPORT_FORMATS = {
    "csv": "results.csv",
    "json": "results.json",
    "md": "report.md",
    "xlsx": "analysis.xlsx",
}
RESUME_FORMATS = {
    "md": "resume.md",
    "json": "resume.json",
    "docx": "resume.docx",
    "pdf": "resume.pdf",
}


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=RESULT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path: Path, payload: dict) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def write_report(path: Path, fmt: str, rows: list[dict], query: str, category: str = "jobs") -> Path:
    """导出岗位搜索报告。"""
    fmt = fmt.strip().lower().lstrip(".")
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = summarize(rows)

    if fmt == "csv":
        _write_csv(path, rows)
    elif fmt == "json":
        _write_json(path, {"query": query, "generated_at": now_text(), "count": len(rows),
                          "summary": {k: dict(v) if isinstance(v, dict) else v
                                      for k, v in summary.items()}, "results": rows})
    elif fmt == "md":
        lines = [f"# 岗位搜索报告：{query}", "", f"生成时间：{now_text()}", "",
                 f"共 {len(rows)} 条结果", ""]
        lines += ["## 技能词频", "", "| 技能 | 出现次数 |", "| --- | --- |"]
        lines += [f"| {name} | {count} |" for name, count in extract_skills(rows).most_common(15)]
        lines += ["", "## 结果明细", ""]
        for index, row in enumerate(rows, 1):
            url = row.get("source_link") or row.get("url", "")
            tier = row.get("site_tier", "unknown")
            tier_note = "正规站点" if tier == "trusted" else ("低可信来源" if tier == "low_quality" else "其他来源")
            # 标题里的 [ ] 会破坏 Markdown 链接语法，需转义
            label = str(row.get("title", "")).replace("[", "\\[").replace("]", "\\]")
            lines += [
                f"### {index}. [{label}]({url})",
                f"- 出处链接（可直接打开/复制）：{url}",
                f"- 来源站点：{row.get('site_label') or row.get('site_name', '')}（{tier_note}）",
                f"- 发布时间：{row.get('published_at', '')}",
                f"- 摘要：{row.get('summary') or row.get('snippet', '')}",
                "",
            ]
        path.write_text("\n".join(lines), encoding="utf-8")
    elif fmt == "xlsx":
        try:
            from openpyxl import Workbook
        except ImportError as exc:  # pragma: no cover - 依赖缺失时明确报错
            raise RuntimeError("导出 Excel 需要安装 openpyxl") from exc
        workbook = Workbook()
        detail = workbook.active
        detail.title = "明细"
        detail.append(RESULT_COLUMNS)
        for row in rows:
            detail.append([row.get(key, "") for key in RESULT_COLUMNS])
        analysis = workbook.create_sheet("分析")
        analysis.append(["类别", "名称", "数值", "说明"])
        for item in build_analysis_rows(rows, query, category):
            analysis.append(item)
        skills = workbook.create_sheet("技能")
        skills.append(["技能", "出现次数"])
        for name, count in extract_skills(rows).most_common():
            skills.append([name, count])
        workbook.save(path)
    else:
        raise ValueError(f"不支持的报告格式：{fmt}")
    return path


def _contact_text(contact: dict | None) -> str:
    labels = {"phone": "电话", "email": "邮箱", "wechat": "微信", "homepage": "主页"}
    return " | ".join(
        f"{labels[key]}：{contact[key]}" for key in labels
        if contact and str(contact.get(key) or "").strip()
    )


def _intent_text(jd: dict, intent: dict | None = None) -> str:
    """求职意向：岗位 / 城市 / 薪资 / 到岗时间，只出现在简历头部。"""
    intent = intent or {}
    parts: list[str] = []
    role = str(intent.get("intended_role") or jd.get("title") or "").strip()
    if role:
        parts.append("求职意向：" + role)
    city = str(intent.get("intended_city") or "").strip()
    if city:
        parts.append("期望城市：" + city)
    salary = str(intent.get("intended_salary") or "").strip()
    if salary:
        parts.append("期望薪资：" + salary)
    availability = str(intent.get("availability") or "").strip()
    if availability:
        parts.append("到岗时间：" + availability)
    return " ｜ ".join(parts)


def write_resume(path: Path, fmt: str, resume: dict, jd: dict, name: str = "",
                 profile_text: str = "", contact: dict | None = None,
                 layout: dict | None = None, intent: dict | None = None) -> Path:
    """导出定制简历；layout 控制所选模板的强调色、头部对齐与项目标签。"""
    fmt = fmt.strip().lower().lstrip(".")
    path.parent.mkdir(parents=True, exist_ok=True)
    layout = dict(layout or {})
    if not layout:
        layout = select_style_profile(jd, profile_text).get("layout") or {}
    intent = intent or {}

    contact_line = _contact_text(contact)
    intent_line = _intent_text(jd, intent)
    if fmt == "md":
        header = f"# {name or '个人简历'}\n\n"
        if contact_line:
            header += contact_line + "\n\n"
        if intent_line:
            header += f"> {intent_line}\n\n"
        else:
            header += f"> 目标岗位：{jd.get('title', '')}\n\n"
        path.write_text(header + resume_plain_text(resume, include_title=False), encoding="utf-8")
    elif fmt == "json":
        _write_json(path, {
            "generated_at": now_text(),
            "name": name,
            "contact": contact or {},
            "target_job": {key: jd.get(key, "") for key in
                           ("title", "company", "city", "salary", "url")},
            "resume": resume,
            "source_profile": profile_text[:8000],
        })
    elif fmt == "docx":
        try:
            from docx import Document
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("导出 DOCX 需要安装 python-docx") from exc
        document = Document()
        _fill_docx(document, resume, name=name, contact=contact, jd=jd,
                   layout=layout, intent=intent)
        _save_docx_atomic(document, path)
    elif fmt == "pdf":
        _write_resume_pdf(path, resume, jd, name=name, contact=contact,
                          layout=layout, intent=intent)
    else:
        raise ValueError(f"不支持的简历格式：{fmt}")
    return path


_PACKAGE_FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
_BUNDLED_FONT = _PACKAGE_FONT_DIR / "NotoSansSC-Regular.ttf"


def _find_cjk_bold_font() -> str | None:
    """查找系统中可用的中文粗体路径。"""
    candidates = [
        # 优先使用系统粗体；云环境没有系统字体时，再用包内分发的 Noto Sans SC
        # 常规字重兜底（ReportLab 不会合成粗体，但至少保证中文不丢字）。
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        str(_BUNDLED_FONT),
        str(Path(__file__).resolve().parents[1] / "assets" / "fonts" / "NotoSansSC-Regular.ttf"),
    ]
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def _cjk_font_candidates() -> list[str]:
    """按优先级返回所有候选字体，供注册失败时逐个回退。"""
    return [
        # 字体放在 career_copilot/assets 内，Docker 的 COPY career_copilot 会一并复制。
        str(_BUNDLED_FONT),
        str(Path(__file__).resolve().parents[1] / "assets" / "fonts" / "NotoSansSC-Regular.ttf"),
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]


def _find_cjk_font() -> str | None:
    """查找中文字体；优先使用随 Python 包分发的字体，确保云构建一定带上。"""
    for path in _cjk_font_candidates():
        if Path(path).is_file():
            return path
    return None


def _write_resume_pdf(path: Path, resume: dict, jd: dict, name: str = "",
                      contact: dict | None = None,
                      layout: dict | None = None,
                      intent: dict | None = None) -> None:
    """用 reportlab 导出中文简历 PDF（专业版式，原子落盘）。"""
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import (
            CondPageBreak,
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("导出 PDF 需要安装 reportlab：pip install reportlab") from exc

    font_path = _find_cjk_font()
    if not font_path:
        raise RuntimeError(
            "未找到中文 PDF 字体；请确认 career_copilot/assets/fonts/"
            "NotoSansSC-Regular.ttf 已随包发布，或安装 fonts-noto-cjk"
        )
    # 云构建可能截断/漏掉包内字体；逐个候选尝试，系统字体可作为回退。
    candidates = [font_path]
    for candidate in _cjk_font_candidates():
        if candidate not in candidates:
            candidates.append(candidate)

    errors: list[str] = []
    font_path = ""
    for candidate in candidates:
        try:
            pdfmetrics.registerFont(TTFont("CJKResume", candidate, subfontIndex=0))
            font_path = candidate
            break
        except Exception as exc:  # noqa: BLE001 - 记录后尝试下一个候选
            errors.append(f"{candidate} ({type(exc).__name__}: {exc})")
    if not font_path:
        raise RuntimeError("中文字体注册失败；尝试过：" + " | ".join(errors))

    bold_path = _find_cjk_bold_font()
    bold_font_name = "CJKResume"
    if bold_path and bold_path != font_path:
        try:
            pdfmetrics.registerFont(
                TTFont("CJKResume-Bold", bold_path, subfontIndex=0)
            )
            bold_font_name = "CJKResume-Bold"
        except Exception:  # noqa: BLE001 - 粗体不可用时退回常规字重
            bold_font_name = "CJKResume"
    # 没有独立粗体时用同一份中文字体，避免标题回退到 Helvetica。
    pdfmetrics.registerFontFamily(
        "CJKResume",
        normal="CJKResume",
        bold=bold_font_name,
        italic="CJKResume",
        boldItalic=bold_font_name,
    )
    font_name = "CJKResume"

    layout = layout or {}
    accent = str(layout.get("accent") or "#2563eb")
    centered = str(layout.get("header_align") or "left") == "center"
    project_labels = bool(layout.get("project_labels", True))
    section_style = str(layout.get("section_style") or "bar")
    header_align = TA_CENTER if centered else 0

    brand = colors.HexColor(accent)
    gray = colors.HexColor("#6b7280")
    dark = colors.HexColor("#111827")
    content_indent = 0.32 * cm
    text_offset = 0.18 * cm

    body_size = float(layout.get("body_size") or 10.0)
    body_leading = float(layout.get("body_leading") or body_size * 1.3)
    section_size = float(layout.get("section_size") or 12.0)
    name_style = ParagraphStyle("RName", fontName=font_name, fontSize=17, leading=21,
                                textColor=dark, spaceAfter=2, alignment=header_align,
                                leftIndent=text_offset)
    meta_style = ParagraphStyle("RMeta", fontName=font_name, fontSize=9, leading=12,
                                textColor=gray, spaceAfter=2, alignment=header_align,
                                leftIndent=text_offset)
    h_style = ParagraphStyle("RH", fontName=font_name, fontSize=section_size,
                             leading=section_size + 3,
                             textColor=brand, spaceBefore=0, spaceAfter=0,
                             leftIndent=text_offset)
    body_style = ParagraphStyle("RBody", fontName=font_name, fontSize=body_size,
                                leading=body_leading, textColor=dark,
                                spaceAfter=2, leftIndent=content_indent)
    item_title_style = ParagraphStyle("RItem", parent=body_style,
                                      fontName=bold_font_name,
                                      textColor=dark, fontSize=body_size + 0.4,
                                      leading=body_size + 4)
    bullet_style = ParagraphStyle("RBullet", parent=body_style,
                                  leftIndent=content_indent + 10,
                                  firstLineIndent=-8, spaceAfter=1)
    small_style = ParagraphStyle("RSmall", parent=body_style, fontSize=9.5,
                                 textColor=gray, spaceAfter=2)
    skill_label_style = ParagraphStyle("RSkillLabel", parent=body_style, fontSize=9.5,
                                       textColor=brand, spaceAfter=0)

    def esc(text) -> str:
        return (str(text or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    result_phrase = (
        r"(?:提升|提高|降低|缩短|减少|增长|覆盖|支撑|服务|处理|完成|实现|落地|"
        r"达到|超过|节省|复用|交付)[^，。；\n]{0,18}?"
        r"\d+(?:\.\d+)?(?:%|ms|s|万|个|条|次|人|倍|小时|分钟|天|周|月)?\+?"
    )
    goal_phrase = r"(?:从\s*0\s*到\s*1|从0到1|0\s*→\s*1|项目\s*owner|owner|独立开发|主导)"
    base_parts = [
        result_phrase,
        goal_phrase,
        r"(?<![\d.])\d+(?:\.\d+)?(?:%|ms|s|万|个|条|次|人|倍)?",
    ]
    emphasis_pattern = re.compile("(" + "|".join(base_parts) + ")")
    outcome_pattern = re.compile(
        "(" + "|".join([
            r"(?:交付|实现|完成|搭建|落地|设计并实现|产出|支撑|保障|提升|降低|缩短|减少|覆盖)"
            r"[^，。；\n]{0,30}",
            *base_parts,
        ]) + ")"
    )

    def em(text, outcome: bool = False) -> str:
        escaped = esc(text)
        return (outcome_pattern if outcome else emphasis_pattern).sub(
            r"<b>\1</b>", escaped
        )

    def section(title: str):
        """章节标题：按岗位 profile 选择色条或黑色细线，不混用。"""
        if section_style == "rule":
            table = Table(
                [[Paragraph(esc(title), h_style)]],
                colWidths=[17.4 * cm],
            )
            table.setStyle(TableStyle([
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#9ca3af")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
            return [CondPageBreak(2.2 * cm), Spacer(1, 0.10 * cm), table]
        table = Table(
            [["", Paragraph(esc(title), h_style)]],
            colWidths=[0.14 * cm, 17.26 * cm],
        )
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (0, 0), brand),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (0, 0), 0),
            ("RIGHTPADDING", (0, 0), (0, 0), 0),
            ("LEFTPADDING", (1, 0), (1, 0), 0),
            ("RIGHTPADDING", (1, 0), (1, 0), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        return [CondPageBreak(2.2 * cm), Spacer(1, 0.08 * cm), table]

    def item_row(left: str, period: str, brand: dict | None = None,
                 link: str = ""):
        parts = [part for part in left.split("  ") if part]
        if brand and parts:
            palette = brand_palette(brand, accent)
            company = parts[0]
            role = "  ".join(parts[1:])
            logo_path = str(brand.get("logo") or "")
            if logo_path and Path(logo_path).is_file():
                logo_markup = (
                    f'<img src="{Path(logo_path).as_posix()}" width="{0.34 * cm}" '
                    f'height="{0.34 * cm}" valign="middle"/>'
                )
            else:
                logo_markup = esc(brand.get("glyph") or "")
            sep = f'<font color="{palette["separator"]}"> | </font>'
            chunks = [logo_markup, f"<b>{esc(company)}</b>"]
            if role:
                chunks.append(f"<b>{esc(role)}</b>")
            if period:
                chunks.append(esc(period))
            if link:
                chunks.append(
                    f'<a href="{esc(link)}"><font color="{palette["separator"]}">'
                    f"<u>{esc(link)}</u></font></a>"
                )
            band_style = ParagraphStyle(
                "RCompanyBand", fontName=font_name, fontSize=body_size,
                leading=body_leading, textColor=dark,
                backColor=colors.HexColor(palette["tag_bg"]),
                borderColor=colors.HexColor(palette["tag_border"]),
                borderWidth=0.5, borderPadding=4, leftIndent=0,
            )
            return Paragraph(sep.join(chunks), band_style)
        left_html = esc(left).replace(
            "  ", f' <font color="{accent}">|</font> '
        )
        row = Table([[Paragraph(left_html, item_title_style),
                      Paragraph(esc(period), small_style)]],
                    colWidths=[12.5 * cm, 3.5 * cm])
        row.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, 0), 0.4, colors.HexColor("#e5e7eb")),
            ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        return row

    def meta_text(text) -> str:
        escaped = esc(text)
        return (
            escaped
            .replace(" | ", f' <font color="{accent}">|</font> ')
            .replace(" ｜ ", f' <font color="{accent}">｜</font> ')
        )

    header_flowables = [Paragraph(esc(name or "个人简历"), name_style)]
    contact_line = _contact_text(contact)
    if contact_line:
        header_flowables.append(Paragraph(meta_text(contact_line), meta_style))
    intent_text = _intent_text(jd, intent)
    if intent_text:
        header_flowables.append(Paragraph(meta_text(intent_text), meta_style))
    header = Table([["", header_flowables]], colWidths=[0.14 * cm, 17.26 * cm])
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 0),
        ("LEFTPADDING", (1, 0), (1, 0), 0),
        ("RIGHTPADDING", (1, 0), (1, 0), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story: list = [header, Spacer(1, 0.08 * cm)]

    if resume.get("summary"):
        story += section("职业概述") + [Paragraph(em(resume["summary"]), body_style)]
    if resume.get("education"):
        story += section("教育背景")
        for item in resume["education"]:
            left = "  ".join(
                str(item.get(k, "")).strip()
                for k in ("school", "degree", "major")
                if str(item.get(k, "")).strip()
            )
            story.append(CondPageBreak(1.2 * cm))
            story.append(item_row(left, str(item.get("period", ""))))
            honors = item.get("honors") or []
            if honors:
                story.append(Paragraph("荣誉：" + esc("、".join(map(str, honors))), small_style))
    if resume.get("courses"):
        story += section("主修课程")
        course_text = "、".join(str(item) for item in resume["courses"] if str(item).strip())
        if course_text:
            course_table = Table([[Paragraph(esc(course_text), body_style)]],
                                 colWidths=[17.2 * cm])
            course_table.setStyle(TableStyle([
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(course_table)
    skill_groups = resume.get("skill_groups") or []
    if skill_groups:
        story += section("专业技能")
        rows = []
        for group in skill_groups:
            label = str(group.get("label") or "").strip()
            items = "、".join(
                str(item) for item in group.get("items") or [] if str(item).strip()
            )
            if items:
                rows.append([
                    Paragraph(esc(label), skill_label_style),
                    Paragraph(esc(items), body_style),
                ])
        if rows:
            tbl = Table(rows, colWidths=[4.2 * cm, 13.0 * cm])
            tbl.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]))
            story.append(tbl)
    elif resume.get("skills"):
        story += section("专业技能")
        skills = [esc(s) for s in resume["skills"] if str(s).strip()]
        cols = 3
        rows = (len(skills) + cols - 1) // cols
        data = []
        for r in range(rows):
            data.append([
                Paragraph("· " + skills[r * cols + c], body_style)
                if r * cols + c < len(skills) else ""
                for c in range(cols)
            ])
        tbl = Table(data, colWidths=[5.6 * cm] * cols)
        tbl.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), font_name),
            ("FONTSIZE", (0, 0), (-1, -1), 10),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(tbl)
    for section_key, title in (("experience", "工作经历"), ("projects", "项目经历")):
        items = resume.get(section_key) or []
        if not items:
            continue
        story += section(title)
        for item in items:
            left = "  ".join(
                str(item.get(k, "")).strip()
                for k in ("company", "name", "role")
                if str(item.get(k, "")).strip()
            )
            story.append(CondPageBreak(1.2 * cm))
            story.append(item_row(
                left, str(item.get("period", "")),
                brand_for(item.get("company"))
                if section_key == "experience" and layout.get("show_logo", True)
                else None,
            ))
            if section_key in ("experience", "projects"):
                link = str(item.get("link") or "").strip()
                if section_key == "projects" and link:
                    story.append(Paragraph(
                        '链接：<a href="' + esc(link) + '"><font color="'
                        + accent + '"><u>' + esc(link) + "</u></font></a>",
                        small_style,
                    ))
                background = str(item.get("background") or "").strip()
                if background:
                    prefix = (
                        "<b>背景与目标：</b>" if project_labels and section_key == "projects"
                        else "<b>背景：</b>" if project_labels else ""
                    )
                    story.append(Paragraph(prefix + em(background), body_style))
                for index, bullet in enumerate(item.get("responsibilities") or []):
                    prefix = "• <b>职责：</b>" if project_labels and index == 0 else "• "
                    story.append(Paragraph(prefix + em(bullet), bullet_style))
                for index, bullet in enumerate(item.get("outcomes") or []):
                    prefix = "• <b>成果：</b>" if project_labels and index == 0 else "• "
                    story.append(Paragraph(prefix + em(bullet, outcome=True), bullet_style))
                if not (item.get("responsibilities") or item.get("outcomes")):
                    for bullet in (item.get("bullets") or []):
                        story.append(Paragraph("• " + em(bullet), bullet_style))
            else:
                for bullet in (item.get("bullets") or []):
                    story.append(Paragraph("• " + em(bullet), bullet_style))
            tech = item.get("tech") or []
            if tech:
                story.append(Paragraph("技术栈：" + esc("、".join(map(str, tech))), small_style))
            story.append(Spacer(1, 0.1 * cm))
    if resume.get("awards"):
        story += section("开源贡献与荣誉")
        for award in resume["awards"]:
            story.append(Paragraph(
                '<font color="' + accent + '"><u>' + esc(award) + "</u></font>",
                bullet_style,
            ))
    for extra in resume.get("extra_sections") or []:
        title = str(extra.get("title") or "").strip()
        items = [str(item) for item in extra.get("items") or [] if str(item).strip()]
        if not title or not items:
            continue
        story += section(title)
        for item in items:
            story.append(Paragraph("• " + esc(item), bullet_style))
    self_eval_block: list = []
    story_without_self_eval = list(story)
    if resume.get("self_evaluation"):
        self_eval_block = section("自我评价") + [
            Paragraph(em(resume["self_evaluation"]), body_style)
        ]
        story += self_eval_block

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(brand)
        canvas.setLineWidth(0.5)
        canvas.line(1.4 * cm, 0.9 * cm, A4[0] - 1.4 * cm, 0.9 * cm)
        canvas.setFillColor(gray)
        canvas.setFont(font_name, 8)
        canvas.drawRightString(A4[0] - 1.4 * cm, 0.55 * cm, str(doc.page))
        canvas.restoreState()

    tmp = path.with_name(path.name + ".tmp")
    doc = SimpleDocTemplate(
        str(tmp), pagesize=A4,
        leftMargin=1.4 * cm, rightMargin=1.4 * cm,
        topMargin=1.0 * cm, bottomMargin=1.0 * cm,
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    # 自我评价是可选段落：如果它单独溢出到第 2 页，优先保留一页投递版。
    if self_eval_block and doc.page > 1:
        tmp.unlink(missing_ok=True)
        doc = SimpleDocTemplate(
            str(tmp), pagesize=A4,
            leftMargin=1.4 * cm, rightMargin=1.4 * cm,
            topMargin=1.0 * cm, bottomMargin=1.0 * cm,
        )
        doc.build(story_without_self_eval, onFirstPage=footer, onLaterPages=footer)
    try:
        tmp.replace(path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"文件正在被占用，请关闭 {path.name} 后再试") from None


def _set_run_font(run, size_pt: float, bold: bool = False,
                  color: str | None = None, font: str = "微软雅黑") -> None:
    """设置 run 字体，含中文（东亚）字体绑定，避免中文回退异常。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run.font.name = font
    run.bold = bold
    run.font.size = Pt(size_pt)
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.append(r_fonts)
    for attr in ("w:eastAsia", "w:ascii", "w:hAnsi"):
        r_fonts.set(qn(attr), font)


def _set_paragraph_bottom_border(paragraph, color: str = "2563EB", size: int = 8) -> None:
    """给段落加底部分割线（python-docx 无对应 API，走 w:pBdr XML）。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    p_pr = paragraph._p.get_or_add_pPr()
    old = p_pr.find(qn("w:pBdr"))
    if old is not None:
        p_pr.remove(old)
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(size))
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), color)
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def _set_paragraph_shading(paragraph, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    p_pr = paragraph._p.get_or_add_pPr()
    old = p_pr.find(qn("w:shd"))
    if old is not None:
        p_pr.remove(old)
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    p_pr.append(shading)


def _set_paragraph_left_border(paragraph, color: str = "2563EB", size: int = 18) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = p_pr.find(qn("w:pBdr"))
    if p_bdr is None:
        p_bdr = OxmlElement("w:pBdr")
        p_pr.append(p_bdr)
    left = OxmlElement("w:left")
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), str(size))
    left.set(qn("w:space"), "6")
    left.set(qn("w:color"), color)
    p_bdr.append(left)


def _set_run_shading(run, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r_pr = run._element.get_or_add_rPr()
    old = r_pr.find(qn("w:shd"))
    if old is not None:
        r_pr.remove(old)
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    r_pr.append(shading)


def _shade_cell(cell, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    old = tc_pr.find(qn("w:shd"))
    if old is not None:
        tc_pr.remove(old)
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    tc_pr.append(shading)


def _append_emphasized_runs(paragraph, text: str, terms: list[str],
                            size: float, color: str | None = None,
                            outcome: bool = False) -> None:
    """给正文中的关键词、结果短语和数字加粗，其余文字保持常规字重。"""
    safe_terms = sorted({term for term in terms if term}, key=len, reverse=True)
    result_phrase = (
        r"(?:提升|提高|降低|缩短|减少|增长|覆盖|支撑|服务|处理|完成|实现|落地|"
        r"达到|超过|节省|复用|交付)[^，。；\n]{0,18}?"
        r"\d+(?:\.\d+)?(?:%|ms|s|万|个|条|次|人|倍|小时|分钟|天|周|月)?\+?"
    )
    goal_phrase = r"(?:从\s*0\s*到\s*1|从0到1|0\s*→\s*1|项目\s*owner|owner|独立开发|主导)"
    parts = [result_phrase, goal_phrase]
    if safe_terms:
        parts.append("|".join(
            rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])"
            for term in safe_terms
        ))
    parts.append(r"(?<![\d.])\d+(?:\.\d+)?(?:%|ms|s|万|个|条|次|人|倍)?")
    if outcome:
        parts.insert(0, r"(?:交付|实现|完成|搭建|落地|设计并实现|产出|支撑|保障|提升|降低|缩短|减少|覆盖)[^，。；\n]{0,30}")
    pattern = re.compile("(" + "|".join(parts) + ")")
    for part in pattern.split(str(text or "")):
        if not part:
            continue
        _set_run_font(paragraph.add_run(part), size,
                      bold=bool(pattern.fullmatch(part)), color=color)


def _docx_heading(document, text: str, accent: str = "2563EB",
                  soft: str = "EEF2FF", style: str = "bar",
                  size: float = 12.0):
    """章节标题：按岗位样式选择左侧色条或黑色细下划线。"""
    from docx.shared import Pt

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(10)
    paragraph.paragraph_format.space_after = Pt(4)
    paragraph.paragraph_format.left_indent = Pt(4 if style != "rule" else 0)
    _set_run_font(paragraph.add_run(text), size, bold=True, color=accent)
    _set_paragraph_bottom_border(
        paragraph, color=accent if style != "rule" else "9CA3AF"
    )
    if style != "rule":
        _set_paragraph_left_border(paragraph, accent)
    return paragraph


def _save_docx_atomic(document, path: Path) -> None:
    """先写临时文件再同名替换；被占用时给明确提示，不生成多版本。"""
    tmp = path.with_name(path.name + ".tmp")
    try:
        document.save(str(tmp))
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise
    try:
        tmp.replace(path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"文件正在被占用，请关闭 {path.name} 后再试") from None


def _fill_docx(document, resume: dict, name: str = "", contact: dict | None = None,
               jd: dict | None = None, layout: dict | None = None,
               intent: dict | None = None) -> None:
    """把结构化简历渲染为专业版式 DOCX。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    layout = layout or {}
    accent = str(layout.get("accent") or "#2563eb").lstrip("#")
    soft = str(layout.get("accent_soft") or "#eef2ff").lstrip("#")
    centered = str(layout.get("header_align") or "left") == "center"
    project_labels = bool(layout.get("project_labels", True))
    section_style = str(layout.get("section_style") or "bar")
    body_size = float(layout.get("body_size") or 10.0)
    body_leading = float(layout.get("body_leading") or body_size * 1.3)
    section_size = float(layout.get("section_size") or 12.0)

    normal = document.styles["Normal"]
    normal.font.name = "微软雅黑"
    normal.font.size = Pt(body_size)
    normal.paragraph_format.line_spacing = Pt(body_leading)

    head = document.add_paragraph()
    if centered:
        head.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(head.add_run(name or "个人简历"), 18, bold=True, color=accent)

    contact_line = _contact_text(contact)
    if contact_line:
        meta = document.add_paragraph()
        meta.paragraph_format.space_after = Pt(2)
        if centered:
            meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run_font(meta.add_run(contact_line), 9.5, color="6b7280")
    intent_text = _intent_text(jd or {}, intent)
    if intent_text:
        intent_para = document.add_paragraph()
        intent_para.paragraph_format.space_after = Pt(2)
        if centered:
            intent_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run_font(intent_para.add_run(intent_text), 9.5, color="6b7280")

    def para(text: str, size: float | None = None, bold: bool = False,
             color: str | None = None, space_after: int = 3):
        p = document.add_paragraph()
        p.paragraph_format.space_after = Pt(space_after)
        if text:
            _set_run_font(p.add_run(text), size or body_size, bold=bold, color=color)
        return p

    def heading(text: str):
        return _docx_heading(
            document, text, accent, soft, style=section_style, size=section_size
        )

    highlight_terms: list[str] = []

    def rich_para(text: str, size: float | None = None,
                  color: str | None = None, space_after: int = 3,
                  outcome: bool = False):
        p = document.add_paragraph()
        p.paragraph_format.space_after = Pt(space_after)
        _append_emphasized_runs(
            p, str(text or ""), highlight_terms, size or body_size,
            color, outcome=outcome
        )
        return p

    def labeled_para(label: str, text: str, size: float | None = None,
                     outcome: bool = False):
        p = document.add_paragraph()
        p.paragraph_format.space_after = Pt(2)
        _set_run_font(p.add_run(label), size or body_size, bold=True)
        _append_emphasized_runs(
            p, str(text or ""), highlight_terms, size or body_size,
            outcome=outcome
        )
        return p

    def labeled_bullet(label: str, text: str, outcome: bool = False):
        p = document.add_paragraph(style="List Bullet")
        p.paragraph_format.space_after = Pt(2)
        if label:
            _set_run_font(p.add_run(label), body_size, bold=True)
        _append_emphasized_runs(
            p, str(text or ""), highlight_terms, body_size, outcome=outcome
        )
        return p

    def bullets(items):
        for b in items:
            p = document.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(2)
            _append_emphasized_runs(p, str(b), highlight_terms, body_size)

    def item_row(left: str, period: str, brand: dict | None = None,
                 link: str = ""):
        if brand:
            parts = [part for part in left.split("  ") if part]
            company = parts[0] if parts else ""
            role = "  ".join(parts[1:])
            palette = brand_palette(brand, accent)
            p = document.add_paragraph()
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(2)
            _set_paragraph_shading(p, palette["tag_bg"].lstrip("#"))
            logo_path = brand.get("logo")
            if logo_path and Path(logo_path).is_file():
                try:
                    p.add_run().add_picture(logo_path, width=Cm(0.40), height=Cm(0.40))
                    p.add_run("  ")
                except Exception:  # noqa: BLE001 - 图片损坏时退回文字徽标
                    logo_path = ""
            if not logo_path:
                logo_run = p.add_run(str(brand.get("glyph") or "") + "  ")
                _set_run_font(
                    logo_run, 8.5, bold=True,
                    color=str(brand.get("foreground") or "FFFFFF").lstrip("#"),
                )
                _set_run_shading(
                    logo_run, str(brand.get("background") or "#1F2329").lstrip("#")
                )
            sep = " | "
            if company:
                _set_run_font(p.add_run(company), 10.5, bold=True, color="1f2937")
            if role:
                _set_run_font(p.add_run(sep), 10.5, bold=True,
                              color=palette["separator"].lstrip("#"))
                _set_run_font(p.add_run(role), 10.5, bold=True, color="1f2937")
            if period:
                _set_run_font(p.add_run(sep), 10.5, bold=True,
                              color=palette["separator"].lstrip("#"))
                _set_run_font(p.add_run(period), 9.5, color="4b5563")
            if link:
                _set_run_font(p.add_run(sep), 10.5, bold=True,
                              color=palette["separator"].lstrip("#"))
                link_run = p.add_run(link)
                _set_run_font(link_run, 9.5, color=palette["separator"].lstrip("#"))
                link_run.font.underline = True
            return
        table = document.add_table(rows=1, cols=2)
        table.autofit = False
        left_cell, right_cell = table.cell(0, 0), table.cell(0, 1)
        left_cell.width = Cm(12.5)
        right_cell.width = Cm(3.5)
        lp = left_cell.paragraphs[0]
        lp.paragraph_format.space_after = Pt(0)
        if brand:
            parts = [part for part in left.split("  ") if part]
            role_text = "  ".join(parts[1:])
            company_text = parts[0] if parts else ""
            if role_text:
                _set_run_font(lp.add_run(role_text), 10.5, bold=True, color="1f2937")
                lp.add_run("  ")
            logo_path = brand.get("logo")
            if logo_path and Path(logo_path).is_file():
                try:
                    lp.add_run().add_picture(logo_path, width=Cm(0.40), height=Cm(0.40))
                    lp.add_run("  ")
                except Exception:  # noqa: BLE001 - 图片损坏时退回文字徽标
                    logo_path = ""
            if not logo_path:
                logo_run = lp.add_run(str(brand.get("glyph") or "") + "  ")
                _set_run_font(
                    logo_run, 8.5, bold=True,
                    color=str(brand.get("foreground") or "FFFFFF").lstrip("#"),
                )
                _set_run_shading(
                    logo_run, str(brand.get("background") or "#1F2329").lstrip("#")
                )
            if company_text:
                company_run = lp.add_run(company_text)
                _set_run_font(company_run, 10.5, bold=True, color="1f2937")
                _set_run_shading(company_run, soft)
        elif left:
            for index, part in enumerate(left.split("  ")):
                if not part:
                    continue
                if index:
                    _set_run_font(lp.add_run(" | "), 10.5, bold=True, color=accent)
                _set_run_font(lp.add_run(part), 10.5, bold=True, color="1f2937")
        rp = right_cell.paragraphs[0]
        rp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        rp.paragraph_format.space_after = Pt(0)
        if period:
            _set_run_font(rp.add_run(period), 9.5, color="6b7280")

    if resume.get("summary"):
        heading("职业概述")
        rich_para(resume["summary"])
    if resume.get("education"):
        heading("教育背景")
        for item in resume["education"]:
            left = "  ".join(
                str(item.get(k, "")).strip()
                for k in ("school", "degree", "major")
                if str(item.get(k, "")).strip()
            )
            item_row(left, str(item.get("period", "")))
            honors = item.get("honors") or []
            if honors:
                para("荣誉：" + "、".join(map(str, honors)), size=9.5, color="6b7280")
    if resume.get("courses"):
        heading("主修课程")
        courses = [str(item) for item in resume["courses"] if str(item).strip()]
        if courses:
            table = document.add_table(rows=1, cols=1)
            cell = table.cell(0, 0)
            _set_run_font(cell.paragraphs[0].add_run("、".join(courses)), 10)
    skill_groups = resume.get("skill_groups") or []
    if skill_groups:
        heading("专业技能")
        rows = []
        for group in skill_groups:
            label = str(group.get("label") or "").strip()
            items = "、".join(
                str(item) for item in group.get("items") or [] if str(item).strip()
            )
            if items:
                rows.append((label, items))
        if rows:
            table = document.add_table(rows=len(rows), cols=2)
            table.autofit = False
            for row_index, (label, items) in enumerate(rows):
                label_cell = table.cell(row_index, 0)
                item_cell = table.cell(row_index, 1)
                label_cell.width = Cm(4.2)
                item_cell.width = Cm(12.4)
                _set_run_font(label_cell.paragraphs[0].add_run(label), 9.5, bold=True,
                              color=accent)
                _set_run_font(item_cell.paragraphs[0].add_run(items), 10)
    elif resume.get("skills"):
        heading("专业技能")
        skills = [str(s) for s in resume["skills"] if str(s).strip()]
        cols = 3
        rows = (len(skills) + cols - 1) // cols
        table = document.add_table(rows=max(rows, 1), cols=cols)
        table.autofit = True
        for i, skill in enumerate(skills):
            cell = table.cell(i // cols, i % cols)
            _set_run_font(cell.paragraphs[0].add_run("· " + skill), 10)
    for section_key, title in (("experience", "工作经历"), ("projects", "项目经历")):
        items = resume.get(section_key) or []
        if not items:
            continue
        heading(title)
        for item in items:
            left = "  ".join(
                str(item.get(k, "")).strip()
                for k in ("company", "name", "role")
                if str(item.get(k, "")).strip()
            )
            link = str(item.get("link") or "").strip()
            brand = (
                brand_for(item.get("company"))
                if section_key == "experience" and layout.get("show_logo", True)
                else None
            )
            item_row(
                left, str(item.get("period", "")), brand,
                link=link if section_key == "projects" and brand else "",
            )
            if section_key in ("experience", "projects"):
                if section_key == "projects" and link and not brand:
                    link_para = document.add_paragraph()
                    link_para.paragraph_format.space_after = Pt(2)
                    _set_run_font(link_para.add_run("链接："), 9.5, color="6b7280")
                    link_run = link_para.add_run(link)
                    _set_run_font(link_run, 9.5, color=accent)
                    link_run.font.underline = True
                background = str(item.get("background") or "").strip()
                if background:
                    label = (
                        "背景与目标：" if project_labels and section_key == "projects"
                        else "背景：" if project_labels else ""
                    )
                    if label:
                        labeled_para(label, background, size=10)
                    else:
                        rich_para(background, size=10)
                for index, bullet in enumerate(item.get("responsibilities") or []):
                    labeled_bullet(
                        "职责：" if project_labels and index == 0 else "",
                        str(bullet),
                    )
                for index, bullet in enumerate(item.get("outcomes") or []):
                    labeled_bullet(
                        "成果：" if project_labels and index == 0 else "",
                        str(bullet), outcome=True,
                    )
                if not (item.get("responsibilities") or item.get("outcomes")):
                    bullets(item.get("bullets") or [])
            else:
                bullets(item.get("bullets") or [])
            tech = item.get("tech") or []
            if tech:
                para("技术栈：" + "、".join(map(str, tech)), size=9.5, color="6b7280")
    if resume.get("awards"):
        heading("开源贡献与荣誉")
        for award in resume["awards"]:
            award_para = document.add_paragraph()
            award_run = award_para.add_run(str(award))
            _set_run_font(award_run, 10, color=accent)
            award_run.font.underline = True
    for extra in resume.get("extra_sections") or []:
        title = str(extra.get("title") or "").strip()
        items = [str(item) for item in extra.get("items") or [] if str(item).strip()]
        if not title or not items:
            continue
        heading(title)
        for item in items:
            para("· " + item, size=10)
    if resume.get("self_evaluation"):
        heading("自我评价")
        rich_para(resume["self_evaluation"])


__all__ = ["REPORT_FORMATS", "RESULT_COLUMNS", "RESUME_FORMATS", "write_report", "write_resume"]
