"""图片 OCR：优先 RapidOCR（本地、无需 Tesseract），失败时再退回 pytesseract。"""

from __future__ import annotations

from pathlib import Path

_ENGINE = None


def _rapidocr_text(path: Path) -> tuple[str, str]:
    global _ENGINE
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        return "", f"未安装 rapidocr-onnxruntime：{exc}"
    try:
        if _ENGINE is None:
            _ENGINE = RapidOCR()
        result, _elapsed = _ENGINE(str(path))
    except Exception as exc:  # noqa: BLE001
        return "", f"RapidOCR 识别失败：{exc}"
    lines: list[str] = []
    for item in result or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            text = str(item[1] or "").strip()
            if text:
                lines.append(text)
    return "\n".join(lines), ""


def ocr_image(path: Path) -> tuple[str, list[str]]:
    """返回 (识别文本, 警告列表)；依赖不可用时优雅降级。"""
    path = Path(path)
    text, warning = _rapidocr_text(path)
    if text.strip():
        return text, []
    if warning:
        try:
            import pytesseract  # type: ignore[import-not-found]
            from PIL import Image

            fallback = pytesseract.image_to_string(Image.open(path), lang="chi_sim+eng")
            if fallback.strip():
                return fallback, [warning + "；已回退 pytesseract"]
        except Exception:
            pass
        return "", [warning]
    return "", ["OCR 未识别到文字"]


__all__ = ["ocr_image"]
