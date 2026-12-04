"""主修课程：把补充说明/档案里的课程请求变成结构化字段。

文本补充说明只是提示词，模型不一定能把「加一栏主修课程」变成 schema 字段；
这里做确定性兜底，保证用户明确要求时一定渲染出这一栏。
"""

from __future__ import annotations

import re

# 仅用于「用户明确要求加主修课程、但没给课程名」时的专业兜底；
# 生成后会附 warning 提醒用户核对，不冒充用户真实修读课程。
MAJOR_COURSE_MAP: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("计算机", "软件", "人工智能", "数据科学", "大数据", "网络工程", "信息安全", "物联网"),
        ("数据结构", "计算机组成原理", "操作系统", "计算机网络",
         "数据库原理", "软件工程"),
    ),
    (
        ("电子", "通信", "自动化", "电气"),
        ("电路分析", "信号与系统", "数字电子技术", "通信原理", "微机原理"),
    ),
    (
        ("数学", "统计"),
        ("数学分析", "高等代数", "概率论与数理统计", "数值分析"),
    ),
)

_SPLIT_RE = re.compile(r"[、,，;；/|]+")
_COURSE_LINE_RE = re.compile(
    r"(?:主修课程|核心课程|专业课程|课程)\s*(?:有|包括|为)?\s*[:：]\s*([^\n。；;]+)"
)
_COURSE_AFTER_RE = re.compile(
    r"(?:主修课程|核心课程|专业课程)\s*(?:有|包括|为)\s*([^\n。；;]+)"
)
_BAD_WORDS = ("简历", "加一栏", "增加", "添加", "请", "帮我", "我的", "主修", "课程")


def _clean_item(value: str) -> str:
    item = str(value or "").strip().strip("。；;：:")
    item = re.sub(r"^(?:课程|课程有|包括|有)\s*", "", item)
    item = item.strip(" 　")
    if len(item) < 2 or len(item) > 30:
        return ""
    if any(word in item for word in _BAD_WORDS):
        return ""
    return item


def split_course_list(value) -> list[str]:
    if isinstance(value, list):
        raw = [str(item) for item in value]
    else:
        raw = _SPLIT_RE.split(str(value or ""))
    result = []
    for item in raw:
        cleaned = _clean_item(item)
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result[:12]


def parse_courses_from_text(text: str) -> list[str]:
    """从补充说明里解析「主修课程：A、B、C」；只有请求没有列表时返回空。"""
    value = str(text or "")
    if not value.strip():
        return []
    for pattern in (_COURSE_LINE_RE, _COURSE_AFTER_RE):
        match = pattern.search(value)
        if match:
            courses = split_course_list(match.group(1))
            if courses:
                return courses
    return []


def courses_for_major(major: str) -> list[str]:
    normalized = str(major or "").strip()
    if not normalized:
        return []
    for keywords, courses in MAJOR_COURSE_MAP:
        if any(keyword in normalized for keyword in keywords):
            return list(courses)
    return []


def courses_from_request(extra_notes: str, profile_fields: dict | None = None
                         ) -> tuple[list[str], bool]:
    """返回 (课程列表, 是否为专业兜底生成)。"""
    fields = profile_fields or {}
    profile_courses = split_course_list(fields.get("courses"))
    if profile_courses:
        return profile_courses, False
    parsed = parse_courses_from_text(extra_notes)
    if parsed:
        return parsed, False
    text = str(extra_notes or "")
    asks = any(word in text for word in ("主修课程", "核心课程", "专业课程"))
    if asks:
        education = fields.get("education") or []
        major = ""
        if education and isinstance(education[0], dict):
            major = str(education[0].get("major") or "")
        generated = courses_for_major(major)
        if generated:
            return generated, True
    return [], False


__all__ = [
    "courses_for_major",
    "courses_from_request",
    "parse_courses_from_text",
    "split_course_list",
]
