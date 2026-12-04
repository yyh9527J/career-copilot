"""自定义栏目：把补充说明里的「加一栏 XXX」解析成结构化 section。

简历 schema 是固定的；用户临时要求新增栏目时，模型没有字段可放。
这里做确定性解析：有内容就写入 extra_sections，没内容就给出明确提醒，
避免再次出现「说了但简历里没有」。
"""

from __future__ import annotations

import re

BUILTIN_TITLES = {
    "职业概述", "教育背景", "专业技能", "工作经历", "项目经历",
    "主修课程", "荣誉", "奖项", "开源贡献与荣誉", "自我评价",
}

_REQUEST_RE = re.compile(
    r"(?:加|增加|添加|新增|补充)"
    r"(?:一栏|一个栏目|一节|一个板块|一个模块|一段)?"
    r"\s*(?:[:：]\s*)?[「“\"']?"
    r"(?P<title>[^，,。；;：:\n「」“”\"']{2,24})"
)
_ITEM_SPLIT_RE = re.compile(r"[、,，;；/|]+")
_BAD_TITLE_WORDS = ("简历", "请", "帮我", "加一栏", "增加", "添加", "栏目", "板块", "模块")
_BAD_ITEM_WORDS = ("简历", "加一栏", "增加", "添加", "请", "帮我", "我的")


def _normalize_title(value: str) -> str:
    title = str(value or "").strip()
    title = re.sub(r"^(?:我的|一个|一栏|新的|新)\s*", "", title)
    title = re.sub(r"(?:栏目|板块|模块|一栏)$", "", title).strip(" 　:：")
    if len(title) < 2 or len(title) > 20:
        return ""
    if any(word in title for word in _BAD_TITLE_WORDS):
        return ""
    return title


def _split_items(value: str) -> list[str]:
    result = []
    for raw in _ITEM_SPLIT_RE.split(str(value or "")):
        item = str(raw or "").strip().strip("。；;：:")
        item = re.sub(r"^(?:包括|有|为)\s*", "", item)
        if len(item) < 2 or len(item) > 80:
            continue
        if any(word in item for word in _BAD_ITEM_WORDS):
            continue
        if item not in result:
            result.append(item)
    return result[:12]


def sections_from_request(extra_notes: str) -> list[dict]:
    """解析「加一栏证书：CET-6、计算机二级」；只有请求没有内容时 items 为空。"""
    text = str(extra_notes or "")
    if not text.strip():
        return []
    results: list[dict] = []
    for match in _REQUEST_RE.finditer(text):
        title = _normalize_title(match.group("title"))
        if not title or title in BUILTIN_TITLES:
            continue
        tail = text[match.end():]
        items: list[str] = []
        content_match = re.match(r"\s*[:：]\s*([^\n]+)", tail)
        if content_match:
            items = _split_items(content_match.group(1))
        if not items:
            line_match = re.match(r"[^\n]*", text[match.start():])
            line = line_match.group(0) if line_match else ""
            colon = re.search(r"[:：]\s*(.+)$", line)
            if colon:
                items = _split_items(colon.group(1))
        if any(item["title"] == title for item in results):
            continue
        results.append({"title": title, "items": items})
    return results


__all__ = ["BUILTIN_TITLES", "sections_from_request"]
