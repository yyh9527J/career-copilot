"""多格式文件解析：把不同格式的文件统一转成带结构信息的纯文本。

设计原则：
- 按扩展名分派解析器，PDF/Excel/Word/CSV/纯文本各有专门处理；
- 可选依赖缺失时优雅降级，不影响其余格式；
- 编码自动探测（UTF-8 → GBK → latin-1），兼容 Windows 中文环境；
- 统一返回 ParsedDocument，附带格式、行数、解析提示等元数据。
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".json", ".log", ".py", ".js", ".ts", ".html", ".htm", ".pdf", ".xlsx", ".docx"}


@dataclass(frozen=True)
class ParsedDocument:
    """解析结果：content 是统一文本，meta 记录格式与解析提示。"""

    content: str
    suffix: str
    meta: dict[str, str] = field(default_factory=dict)

    def as_context(self) -> str:
        """转成给模型看的带元信息文本。"""
        bits = [f"[文件格式：{self.suffix}]"]
        for key, value in self.meta.items():
            bits.append(f"[{key}：{value}]")
        bits.append("")
        bits.append(self.content)
        return "\n".join(bits)


def decode_text(raw: bytes) -> tuple[str, str]:
    """按 UTF-8 → GBK → latin-1 顺序解码，返回 (文本, 使用的编码)。"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def _parse_csv(text: str, delimiter: str = ",") -> str:
    """CSV/TSV 按行列结构输出，保留表头与行号。"""
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    lines = []
    for index, row in enumerate(reader, 1):
        if not row:
            continue
        lines.append(f"第{index}行：" + " | ".join(cell.strip() for cell in row))
        if index >= 500:
            lines.append("（表格超过 500 行，仅展示前 500 行）")
            break
    return "\n".join(lines)


def _parse_pdf(path: Path) -> tuple[str, dict[str, str]]:
    try:
        import pdfplumber
    except ImportError:
        return "", {"解析提示": "需要安装 pdfplumber 才能解析 PDF"}
    parts = []
    with pdfplumber.open(path) as pdf:
        for page_no, page in enumerate(pdf.pages, 1):
            text = page.extract_text() or ""
            if text.strip():
                parts.append(f"【第{page_no}页】\n{text}")
            tables = page.extract_tables() or []
            for table_no, table in enumerate(tables, 1):
                rows = [" | ".join(str(cell or "") for cell in row) for row in table]
                parts.append(f"【第{page_no}页 表格{table_no}】\n" + "\n".join(rows))
    return "\n\n".join(parts), {"页数": str(len(parts))}


def _parse_excel(path: Path) -> tuple[str, dict[str, str]]:
    try:
        from openpyxl import load_workbook
    except ImportError:
        return "", {"解析提示": "需要安装 openpyxl 才能解析 Excel"}
    workbook = load_workbook(path, read_only=True, data_only=True)
    parts = []
    for sheet in workbook.worksheets:
        lines = []
        for row_no, row in enumerate(sheet.iter_rows(values_only=True), 1):
            values = ["" if value is None else str(value) for value in row]
            if any(values):
                lines.append(f"第{row_no}行：" + " | ".join(values))
            if row_no >= 300:
                lines.append("（工作表超过 300 行，仅展示前 300 行）")
                break
        parts.append(f"【工作表：{sheet.title}】\n" + "\n".join(lines))
    workbook.close()
    return "\n\n".join(parts), {"工作表数": str(len(parts))}


def _parse_docx(path: Path) -> tuple[str, dict[str, str]]:
    try:
        from docx import Document
    except ImportError:
        return "", {"解析提示": "需要安装 python-docx 才能解析 Word"}
    document = Document(path)
    parts = []
    for para in document.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style = para.style.name if para.style else ""
        prefix = f"[{style}] " if style and "Head" in style else ""
        parts.append(prefix + text)
    for table_no, table in enumerate(document.tables, 1):
        rows = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        parts.append(f"【表格{table_no}】\n" + "\n".join(rows))
    return "\n".join(parts), {"段落数": str(len(parts))}


def parse_document(path: Path) -> ParsedDocument:
    """按扩展名解析文件，失败时返回带错误说明的 ParsedDocument。"""
    suffix = path.suffix.lower()
    meta: dict[str, str] = {}

    try:
        raw = path.read_bytes()
    except Exception as exc:  # noqa: BLE001
        return ParsedDocument(content=f"文件读取失败：{exc}", suffix=suffix, meta={"错误": str(exc)})

    if suffix in {".pdf", ".xlsx", ".docx"}:
        try:
            if suffix == ".pdf":
                content, meta = _parse_pdf(path)
            elif suffix == ".xlsx":
                content, meta = _parse_excel(path)
            else:
                content, meta = _parse_docx(path)
        except Exception as exc:  # noqa: BLE001
            content = f"文件解析失败：{exc}"
            meta = {"错误": str(exc)}
        return ParsedDocument(content=content, suffix=suffix, meta=meta)

    text, encoding = decode_text(raw)
    meta["编码"] = encoding
    if suffix in {".csv", ".tsv"}:
        content = _parse_csv(text, "\t" if suffix == ".tsv" else ",")
        meta["结构"] = "按行列解析"
    else:
        content = text
    return ParsedDocument(content=content, suffix=suffix, meta=meta)


__all__ = ["SUPPORTED_SUFFIXES", "ParsedDocument", "decode_text", "parse_document"]
