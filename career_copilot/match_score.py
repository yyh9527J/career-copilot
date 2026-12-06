"""岗位与用户背景的结构化匹配评分：纯规则实现，不调用模型。

维度与权重：
- 技术栈覆盖 60%：必备技能占 65%、加分技能占 35%；
  技能出现在项目 tech_stack / features / 代码工作点记 1.0，只在自述里出现记 0.8；
- 城市 15%、薪资 15%：用户没填期望时，这两项从权重中移除，剩余维度归一化；
- 经验 / 学历 10%。

总分 = 100 × 加权和；≥75 推荐、60-74 可投、45-59 谨慎、<45 不建议。
目标为 AI 应用岗时，40-59 记为谨慎：相邻技能多，避免把“差一点”的岗位直接判死。
硬条件（只看某城市、低于某薪资不考虑）只在用户明确表达时启用，
且只打标签、给出原因，不在结果里静默过滤。
"""

from __future__ import annotations

import math
import re
from collections import Counter

from career_copilot.matcher import _tokens as _tokenize

BASE_WEIGHTS = {"tech": 0.6, "city": 0.15, "salary": 0.15, "experience": 0.1}
REQUIRED_SKILL_WEIGHT = 0.65
BONUS_SKILL_WEIGHT = 0.35
PROJECT_EVIDENCE = 1.0
PROFILE_EVIDENCE = 0.8
BONUS_MARKERS = ("加分", "优先", "更佳", "plus", "bonus", "了解", "可选", "nice to have")
HARD_MARKERS = ("只看", "只考虑", "必须", "不接受", "不考虑", "硬性", "只接受")
DEGREE_LABELS = {4: "博士", 3: "硕士", 2: "本科", 1: "大专", 0: "高中"}
AI_APP_CAUTIOUS_FLOOR = 40.0


def verdict_for(score: int | float, cautious_floor: float = 45.0) -> tuple[str, str]:
    """按分数返回 (verdict, 中文标签)；AI 应用目标可把谨慎线下调到 40。"""
    value = float(score or 0)
    if value >= 75:
        return "recommend", "推荐"
    if value >= 60:
        return "ok", "可投"
    if value >= cautious_floor:
        return "cautious", "谨慎"
    return "avoid", "不建议"


ROLE_FAMILY_LABELS = {
    "app": "AI 应用/Agent",
    "test": "测试/质量",
    "game": "游戏",
    "algorithm": "算法/研究",
    "backend": "后端/全栈",
    "product": "产品",
    "other": "其他",
}
# 目标为 AI 应用岗时，这些岗位族属于“方向不符”，不应只靠技能关键词给可投。
DIRECTION_PENALTY = {"test": 40, "game": 40, "algorithm": 15, "backend": 10, "product": 10}


def role_family(jd: dict) -> str:
    """按标题给岗位族做粗分类；只用于方向门控，不替代语义理解。"""
    title = str(jd.get("title") or "").lower()
    text = f"{title} {jd.get('responsibilities') or ''} {jd.get('requirements') or ''}".lower()
    if any(word in title for word in ("测试", "qa", "质量")):
        return "test"
    if "游戏" in title and any(word in title for word in ("算法", "ai", "研发")):
        return "game"
    if any(word in title for word in ("产品", "运营")):
        return "product"
    # “AI 全栈”仍算 AI 应用；“AI 后端/算法”按后端处理，避免误伤。
    if "全栈" in title and "ai" in title:
        return "app"
    if any(word in title for word in ("全栈", "前端", "后端", "java", "go")):
        return "backend"
    # “大模型应用/大模型开发”是应用岗，不是算法研究；先于“大模型”关键词判断。
    if any(word in title for word in ("大模型应用", "大模型开发", "llm应用", "llm 应用")):
        return "app"
    # 算法/研究优先于 agent，避免“具身 agent 算法”被当成 Agent 应用。
    if any(word in title for word in ("算法", "研究", "大模型", "具身", "机器人", "音频", "语音")):
        return "algorithm"
    if any(word in title for word in ("agent", "智能体", "ai应用", "ai 应用", "rag", "llm")):
        return "app"
    if any(word in text for word in ("agent", "智能体", "rag", "llm", "大模型应用")):
        return "app"
    return "other"


_ALT_MARKERS = (
    "至少一种", "至少一门", "至少一类", "至少一个", "任一",
    "任意一种", "任意一门", "满足其一", "之一",
)
# 真实 JD 还常写“至少熟练掌握 Golang/Java/PHP/Python/C++ 一门”。
# 只查固定短语会漏掉这种结构，导致五门语言被逐项当成必备。
_ALT_PATTERNS = (
    re.compile(r"至少[^。；;\n]{0,80}?(?:一门|一种|一类|一个)"),
    re.compile(r"任一|任意一种|任意一门|满足其一|之一"),
)
# 同一能力的不同写法；匹配前统一，避免“画像写 LLM、JD 写大模型”被当成缺失。
_SKILL_TEXT_ALIASES = (
    (re.compile(r"(?<![a-z0-9])golang(?![a-z0-9])", re.I), "go"),
    (re.compile(r"(?<![a-z0-9])functioncall(?![a-z0-9])", re.I), "function calling"),
    (re.compile(r"(?<![a-z0-9])function[\s_-]*call(?:ing)?(?![a-z0-9])", re.I), "function calling"),
    (re.compile(r"大模型", re.I), "llm"),
    (re.compile(r"(?<![a-z0-9])llms?(?![a-z0-9])", re.I), "llm"),
)

# 相邻技能的可迁移系数：目标技能 -> (同族技能, 迁移折扣)。
# 例：会 LangGraph 不等于会 LangChain，但不应按“完全不会”计 0；
# 会 Python 的后端经验对 Node/Go 有部分迁移，但不等于熟练。
SKILL_FAMILIES: dict[str, tuple[str, ...]] = {
    "langchain": ("langgraph", "llamaindex", "dify", "coze", "spring ai", "semantic kernel"),
    "langgraph": ("langchain", "llamaindex", "dify", "coze", "spring ai", "semantic kernel"),
    "llamaindex": ("langchain", "langgraph", "dify", "coze", "spring ai", "semantic kernel"),
    "dify": ("langchain", "langgraph", "llamaindex", "coze", "n8n"),
    "coze": ("dify", "langchain", "langgraph", "llamaindex", "n8n"),
    "python": ("java", "go", "node.js", "javascript", "typescript"),
    "java": ("python", "go", "node.js", "typescript"),
    "go": ("python", "java", "node.js"),
    "node.js": ("javascript", "typescript", "python", "java"),
    "javascript": ("typescript", "node.js", "python", "react", "vue"),
    "typescript": ("javascript", "node.js", "python"),
    "fastapi": ("flask", "django", "spring boot", "node.js"),
    "flask": ("fastapi", "django", "spring boot"),
    "django": ("fastapi", "flask", "spring boot"),
    "spring boot": ("fastapi", "flask", "django"),
    "mysql": ("postgresql", "sqlite", "redis", "mongodb"),
    "postgresql": ("mysql", "sqlite", "redis"),
    "sqlite": ("mysql", "postgresql"),
    "redis": ("mysql", "postgresql", "mongodb"),
    "react": ("vue", "javascript", "typescript", "next.js"),
    "vue": ("react", "javascript", "typescript", "next.js"),
    "next.js": ("react", "vue", "javascript", "typescript"),
    "css": ("javascript", "typescript", "react", "vue"),
    "milvus": ("chroma", "faiss", "pinecone", "向量数据库"),
    "chroma": ("milvus", "faiss", "pinecone", "向量数据库"),
    "faiss": ("milvus", "chroma", "pinecone", "向量数据库"),
    "pinecone": ("milvus", "chroma", "faiss", "向量数据库"),
    "向量数据库": ("milvus", "chroma", "faiss", "pinecone"),
    "sft": ("lora", "qlora", "微调"),
    "lora": ("sft", "qlora", "微调"),
    "qlora": ("sft", "lora", "微调"),
    "agent": ("multi-agent", "mcp", "function calling"),
    "multi-agent": ("agent", "mcp", "function calling"),
    "mcp": ("agent", "multi-agent", "function calling"),
    "function calling": ("agent", "mcp", "multi-agent"),
    "rag": ("检索增强", "向量数据库"),
    "restful": ("api", "sse", "websocket"),
    "sse": ("websocket", "restful", "api"),
    "websocket": ("sse", "restful", "api"),
}

# AI 应用岗的核心栈：这些技能决定“能不能上手”，其余必备技能更多是“进来后再补”。
CORE_SKILLS = {
    "python", "java", "go", "node.js", "javascript", "typescript",
    "fastapi", "flask", "django", "spring boot",
    "sql", "mysql", "postgresql", "sqlite", "redis", "mongodb",
    "git", "docker",
    "langchain", "langgraph", "llamaindex", "dify", "coze",
    "rag", "检索增强", "agent", "multi-agent", "mcp", "function calling",
    "prompt", "prompt engineering", "llm", "api", "restful", "sse", "websocket",
}

# 迁移折扣按“目标技能”的稀缺程度分档，而不是按来源技能。
TRANSFER_CREDIT = {
    "langchain": 0.7, "langgraph": 0.7, "llamaindex": 0.7,
    "dify": 0.5, "coze": 0.5,
    "python": 0.5, "java": 0.4, "go": 0.4, "node.js": 0.4,
    "javascript": 0.4, "typescript": 0.4, "css": 0.3,
    "fastapi": 0.6, "flask": 0.6, "django": 0.6, "spring boot": 0.4,
    "mysql": 0.5, "postgresql": 0.5, "sqlite": 0.5, "redis": 0.4,
    "react": 0.4, "vue": 0.4, "next.js": 0.4,
    "milvus": 0.5, "chroma": 0.5, "faiss": 0.5, "pinecone": 0.5,
    "向量数据库": 0.5, "sft": 0.5, "lora": 0.5, "qlora": 0.5, "微调": 0.5,
    "agent": 0.6, "multi-agent": 0.5, "mcp": 0.6, "function calling": 0.6,
    "rag": 0.7, "restful": 0.5, "sse": 0.4, "websocket": 0.4,
}


def _canonical_skill_text(value: str) -> str:
    """把技能/文本里的常见同义写法统一成 canonical 形式。"""
    text = str(value or "")
    for pattern, replacement in _SKILL_TEXT_ALIASES:
        text = pattern.sub(replacement, text)
    return text


def _alternative_groups(jd: dict, required: list[str]) -> list[list[str]]:
    """把“Python/Java/TypeScript 至少一种”这类要求合并成一个技能组。

    真实 JD 里大量出现“至少一种/任一/或”的技能并列；逐项当必备会把
    “会 Python”误判成“缺 Java、缺 TypeScript”，从而系统性压低分数。
    """
    candidates: list[list[str]] = []
    for line in jd.get("requirements") or []:
        text = str(line)
        has_alt = any(marker in text for marker in _ALT_MARKERS)
        has_alt = has_alt or any(pattern.search(text) for pattern in _ALT_PATTERNS)
        if not has_alt and "或" not in text:
            continue
        members = [skill for skill in required if skill_in_text(skill, text)]
        if len(members) >= 2:
            candidates.append(members)

    groups: list[list[str]] = []
    used: set[str] = set()
    for members in candidates:
        fresh = [skill for skill in members if skill not in used]
        if len(fresh) >= 2:
            groups.append(fresh)
            used.update(fresh)
    return groups


def _schedule_penalty(jd: dict, prefs: dict | None) -> tuple[int, bool, str]:
    """按每周到岗天数和实习月数扣分；6 天及以上直接判不建议。"""
    prefs = prefs or {}
    available_days = int(prefs.get("days_per_week") or 5)
    available_months = float(prefs.get("months") or 6)
    text = _jd_text(jd)

    days = None
    match = re.search(r"每周[^。；;]{0,20}?(\d)\s*天", text)
    if match:
        days = int(match.group(1))
    months = None
    match = re.search(
        r"(?:连续|实习|至少|不少于)[^。；;]{0,12}?(\d+(?:\.\d+)?)\s*个?月", text
    )
    if match:
        months = float(match.group(1))

    blocked = False
    penalty = 0
    reasons: list[str] = []
    if days is not None:
        if days >= 6 and available_days < 6:
            blocked = True
            reasons.append(
                f"每周到岗 {days} 天，超出你可用的 {available_days} 天；这是硬约束"
            )
        elif days > available_days:
            # 5 天 vs 4 天不是小差距：每周少一天可用时间，直接扣一个档位。
            penalty += 10
            reasons.append(
                f"每周到岗 {days} 天，高于你可用的 {available_days} 天"
            )
    if months is not None and months > available_months:
        penalty += 5
        reasons.append(
            f"实习要求 {months:g} 个月，高于你可用的 {available_months:g} 个月"
        )
    return penalty, blocked, "；".join(reasons)


def _direction_gate(jd: dict, target_family: str | None) -> tuple[int, str] | None:
    """返回 (扣分, 原因)；仅当目标族是 AI 应用时拦截明确不符的岗位族。"""
    if str(target_family or "").strip().lower() not in {"ai_app", "ai-app", "app"}:
        return None
    family = role_family(jd)
    # AI 后端仍可能是 AI 应用邻近岗：只扣分、不判死；纯后端才由调用方判方向不符。
    if family not in DIRECTION_PENALTY:
        return None
    reason = (
        f"岗位方向为{ROLE_FAMILY_LABELS[family]}，与目标 AI 应用岗不一致；"
        "技能关键词重合不代表方向匹配"
    )
    return DIRECTION_PENALTY[family], reason


def skill_in_text(skill: str, text: str) -> bool:
    """技能是否出现在文本中：优先按词元精确匹配，避免 Java 命中 JavaScript。"""
    skill = str(skill or "").strip()
    text = str(text or "")
    if not skill or not text:
        return False
    skill = _canonical_skill_text(skill)
    text = _canonical_skill_text(text)
    skill_tokens = _tokenize(skill)
    if skill_tokens and skill_tokens <= _tokenize(text):
        return True
    # 带空格的组合技能（如 Spring Boot）按去空格子串再判断一次
    if " " in skill:
        compact_skill = re.sub(r"\s+", "", skill.lower())
        compact_text = re.sub(r"\s+", "", text.lower())
        return bool(compact_skill) and compact_skill in compact_text
    return False


def parse_salary(value: str) -> tuple[float, float] | None:
    """把薪资文本解析为「千元/月」区间；无法判断时返回 None。"""
    text = str(value or "").lower().replace(" ", "").replace("，", ",")
    if not text or "面议" in text or "不限" in text:
        return None
    numbers = [float(item) for item in re.findall(r"\d+(?:\.\d+)?", text)]
    if not numbers:
        return None
    low, high = min(numbers[:2]), max(numbers[:2])
    if "天" in text:
        low, high = low * 22 / 1000, high * 22 / 1000
    elif "年" in text and ("万" in text or "w" in text):
        low, high = low / 12 * 10, high / 12 * 10
    elif "万" in text or "w" in text:
        low, high = low * 10, high * 10
    elif "元" in text and "千" not in text and "k" not in text:
        low, high = low / 1000, high / 1000
    return (low, high)


def parse_years(value: str) -> tuple[float, float] | None:
    """解析经验要求文本为 (最低年限, 最高年限)。"""
    text = str(value or "").strip()
    if not text:
        return None
    if re.search(r"应届|在校|实习|不限|无经验", text):
        return (0.0, 0.0)
    match = re.search(r"(\d+(?:\.\d+)?)\s*[-~至到]\s*(\d+(?:\.\d+)?)\s*年", text)
    if match:
        return (float(match.group(1)), float(match.group(2)))
    match = re.search(r"(\d+(?:\.\d+)?)\s*年以上", text)
    if match:
        return (float(match.group(1)), 99.0)
    match = re.search(r"(\d+(?:\.\d+)?)\s*年以内", text)
    if match:
        return (0.0, float(match.group(1)))
    match = re.search(r"(\d+(?:\.\d+)?)\s*年", text)
    if match:
        value = float(match.group(1))
        return (value, value)
    return None


def degree_rank(value: str) -> int:
    """学历文本 → 等级；无法判断返回 -1。"""
    text = str(value or "")
    for keyword, rank in (("博士", 4), ("硕士", 3), ("研究生", 3),
                          ("本科", 2), ("大专", 1), ("专科", 1), ("高中", 0)):
        if keyword in text:
            return rank
    return -1


def jd_education(jd: dict) -> str:
    """兼容手工 JD 的 education 与解析产物的 degree 字段。"""
    return str(jd.get("education") or jd.get("degree") or "")


def best_degree(profile_fields: dict | None) -> int:
    """从结构化教育经历里取最高学历等级。"""
    ranks = [
        degree_rank(str(item.get("degree") or ""))
        for item in (profile_fields or {}).get("education") or []
        if isinstance(item, dict)
    ]
    valid = [rank for rank in ranks if rank >= 0]
    return max(valid) if valid else -1


def years_from_periods(experiences: list[dict] | None) -> float:
    """按经历时间段累计工作年限（月数/12），解析不了的不计入。"""
    total = 0.0
    pattern = re.compile(
        r"(\d{4})[.\-/年]?(\d{1,2})?\s*[-~至到—]\s*(\d{4})[.\-/年]?(\d{1,2})?"
    )
    for item in experiences or []:
        if not isinstance(item, dict):
            continue
        match = pattern.search(str(item.get("period") or ""))
        if not match:
            continue
        year1, month1 = int(match.group(1)), int(match.group(2) or 1)
        year2, month2 = int(match.group(3)), int(match.group(4) or 1)
        months = (year2 - year1) * 12 + (month2 - month1)
        if months > 0:
            total += months / 12
    return round(min(total, 30.0), 1)


def detect_hard_filters(text: str) -> bool:
    """用户是否明确表达了硬条件（只看 / 必须 / 不接受…）。"""
    value = str(text or "")
    return any(marker in value for marker in HARD_MARKERS)


def _jd_text(jd: dict) -> str:
    parts = [str(jd.get("title") or "")]
    parts += [str(item) for item in jd.get("responsibilities") or []]
    parts += [str(item) for item in jd.get("requirements") or []]
    parts += [str(item) for item in jd.get("skills") or []]
    return "\n".join(parts)


def _skill_kind(skill: str, jd_text: str) -> str:
    """判断技能是必备还是加分：出现「加分/优先/了解」语境视为加分。"""
    target = str(skill or "").strip().lower()
    text = jd_text.lower()
    if not target:
        return "required"
    if re.fullmatch(r"[a-z0-9+#. ]+", target):
        pattern = r"(?<![a-z0-9])" + re.escape(target) + r"(?![a-z0-9])"
    else:
        pattern = re.escape(target)
    positions = [match.start() for match in re.finditer(pattern, text)]
    if not positions:
        return "required"
    for position in positions:
        window = text[max(0, position - 30): position + len(target) + 30]
        if not any(marker in window for marker in BONUS_MARKERS):
            return "required"
    return "bonus"


def _skill_evidence(skill: str, profile_text: str,
                    project_profiles: list[dict] | None) -> float:
    """技能证据：项目里有 1.0，只在自述里有 0.8，都没有 0。"""
    for project in project_profiles or []:
        parts = [str(project.get("one_liner") or "")]
        parts += [str(item) for item in project.get("tech_stack") or []]
        parts += [str(item) for item in project.get("features") or []]
        parts += [str(item) for item in project.get("evidence") or []]
        parts += [
            str(point.get("summary") or "")
            for point in project.get("code_points") or []
            if isinstance(point, dict)
        ]
        if skill_in_text(skill, " ".join(parts)):
            return PROJECT_EVIDENCE
    if skill_in_text(skill, profile_text):
        return PROFILE_EVIDENCE
    return 0.0


def _is_core_skill(skill: str) -> bool:
    return _canonical_skill_text(skill).strip().lower() in CORE_SKILLS


def _transferable_evidence(skill: str, profile_text: str,
                           project_profiles: list[dict] | None) -> float:
    """相邻技能的部分证据：只补“完全没写过”的技能，不覆盖已有证据。"""
    key = _canonical_skill_text(skill).strip().lower()
    aliases = SKILL_FAMILIES.get(key)
    credit = TRANSFER_CREDIT.get(key, 0.0)
    if not aliases or credit <= 0:
        return 0.0
    best = 0.0
    for alias in aliases:
        value = _skill_evidence(alias, profile_text, project_profiles)
        if value > best:
            best = value
    return round(best * credit, 2)


def _grad_years(text: str) -> set[int]:
    """从“26届 / 2026届 / 27、28届”提取毕业年份。"""
    years: set[int] = set()
    for match in re.finditer(r"(20\d{2}|\d{2})\s*届", str(text or "")):
        raw = match.group(1)
        value = int(raw)
        if value < 100:
            value += 2000
        if 2000 <= value <= 2100:
            years.add(value)
    return years


def _grad_year_blocked(jd: dict, prefs: dict | None) -> tuple[bool, str]:
    """届别硬门槛：岗位写明 26 届且候选人是 27/28 届时，不应投。"""
    prefs = prefs or {}
    target = {int(item) for item in prefs.get("grad_years") or []}
    if not target:
        return False, ""
    text = " ".join([
        str(jd.get("title") or ""),
        " ".join(str(item) for item in jd.get("requirements") or []),
        " ".join(str(item) for item in jd.get("responsibilities") or []),
        " ".join(str(item) for item in jd.get("skills") or []),
    ])
    years = _grad_years(text)
    if not years:
        return False, ""
    if years & target:
        return False, ""
    return (
        True,
        "届别门槛：岗位面向 " + "/".join(str(y) for y in sorted(years))
        + " 届，目标是 " + "/".join(str(y) for y in sorted(target)) + " 届",
    )


def _city_score(jd_city: str, expected: str) -> tuple[float | None, bool | None, str]:
    """城市维度分数、是否满足、原因。未填期望城市时返回 (None, None, "")。"""
    expected = str(expected or "").strip()
    if not expected:
        return None, None, ""
    jd_city = str(jd_city or "").strip()
    if not jd_city:
        return 0.5, None, "岗位未标注城市，城市维度按未知处理"
    expected_parts = [part for part in re.split(r"[/、,，\s]+", expected) if part]
    if any(part in jd_city or jd_city in part for part in expected_parts):
        return 1.0, True, ""
    return 0.0, False, f"城市不匹配：岗位在 {jd_city}，你期望 {expected}"


def _salary_score(jd_salary: str, expected: str) -> tuple[float | None, bool | None, str]:
    """薪资维度分数、是否满足、原因。未填期望薪资时返回 (None, None, "")。"""
    expected_range = parse_salary(expected)
    if expected_range is None:
        return None, None, ""
    jd_range = parse_salary(jd_salary)
    if jd_range is None:
        return 0.5, None, "岗位未标注薪资，薪资维度按未知处理"
    expected_low = expected_range[0]
    jd_high = jd_range[1]
    if jd_high >= expected_low:
        return 1.0, True, ""
    if jd_high >= expected_low * 0.8:
        return 0.6, False, f"薪资略低于期望：岗位 {jd_salary}，期望 {expected}"
    return 0.2, False, f"薪资低于期望：岗位 {jd_salary}，期望 {expected}"


def _experience_score(jd: dict, user_years: float,
                      user_degree: int) -> tuple[float, list[str]]:
    """经验 60% + 学历 40%，返回分数与不匹配原因。"""
    reasons: list[str] = []
    jd_years = parse_years(str(jd.get("experience") or ""))
    if jd_years is None:
        exp_ratio = 0.6
    elif jd_years[0] <= 0:
        exp_ratio = 1.0
    else:
        gap = jd_years[0] - float(user_years or 0)
        if gap <= 0:
            exp_ratio = 1.0
        elif gap <= 1:
            exp_ratio = 0.6
        elif gap <= 2:
            exp_ratio = 0.35
        else:
            exp_ratio = 0.15
        if gap > 1:
            reasons.append(
                f"经验要求 {jd.get('experience')}，你目前约 {user_years:g} 年"
            )

    jd_degree = degree_rank(jd_education(jd))
    if jd_degree < 0 or user_degree < 0:
        edu_ratio = 0.6
    elif user_degree >= jd_degree:
        edu_ratio = 1.0
    elif user_degree == jd_degree - 1:
        edu_ratio = 0.5
        reasons.append(
            f"学历要求 {jd_education(jd)}，你目前是 {DEGREE_LABELS.get(user_degree, '其他')}"
        )
    else:
        edu_ratio = 0.2
        reasons.append(
            f"学历要求 {jd_education(jd)}，你目前是 {DEGREE_LABELS.get(user_degree, '其他')}"
        )
    return 0.6 * exp_ratio + 0.4 * edu_ratio, reasons


def score_match(jd: dict, profile_text: str,
                project_profiles: list[dict] | None = None,
                prefs: dict | None = None,
                target_family: str | None = None) -> dict:
    """计算单个岗位的结构化匹配结果。

    prefs 可包含：city / salary / degree（学历等级）/ years（工作年限）/
    hard_city / hard_salary。硬条件只影响 verdict 与原因，不过滤结果。
    target_family="ai_app" 时，对测试/游戏/算法研究岗做方向门控。
    """
    prefs = prefs or {}
    jd_text = _jd_text(jd)
    skills: list[str] = []
    seen: set[str] = set()
    for item in jd.get("skills") or []:
        skill = str(item).strip()
        key = skill.lower()
        if skill and key not in seen:
            seen.add(key)
            skills.append(skill)

    required = [skill for skill in skills if _skill_kind(skill, jd_text) == "required"]
    bonus = [skill for skill in skills if _skill_kind(skill, jd_text) == "bonus"]
    evidence = {
        skill: _skill_evidence(skill, profile_text, project_profiles)
        for skill in skills
    }
    transferred: list[str] = []
    for skill in skills:
        if evidence[skill] > 0:
            continue
        credit = _transferable_evidence(skill, profile_text, project_profiles)
        if credit > 0:
            evidence[skill] = credit
            transferred.append(skill)
    matched = [skill for skill in skills if evidence[skill] > 0]
    groups = _alternative_groups(jd, required)
    grouped = {skill for group in groups for skill in group}
    required_units: list[tuple[list[str], bool]] = [
        (group, True) for group in groups
    ]
    required_units += [([skill], False) for skill in required if skill not in grouped]
    missing_required = []
    for members, is_group in required_units:
        if max(evidence[skill] for skill in members) == 0:
            label = "/".join(members) + ("（至少一种）" if is_group else "")
            missing_required.append(label)
    missing_bonus = [skill for skill in bonus if evidence[skill] == 0]

    required_cov = 0.0
    if required_units:
        unit_weights = [
            1.0 if any(_is_core_skill(skill) for skill in members) else 0.45
            for members, _is_group in required_units
        ]
        required_cov = sum(
            weight * max(evidence[skill] for skill in members)
            for weight, (members, _is_group) in zip(unit_weights, required_units)
        ) / sum(unit_weights)

    if required_units and bonus:
        bonus_cov = sum(evidence[skill] for skill in bonus) / len(bonus)
        tech = REQUIRED_SKILL_WEIGHT * required_cov + BONUS_SKILL_WEIGHT * bonus_cov
    elif required_units:
        tech = required_cov
    elif bonus:
        tech = sum(evidence[skill] for skill in bonus) / len(bonus)
    else:
        tech = 0.5

    city_ratio, city_ok, city_reason = _city_score(
        str(jd.get("city") or ""), str(prefs.get("city") or "")
    )
    salary_ratio, salary_ok, salary_reason = _salary_score(
        str(jd.get("salary") or ""), str(prefs.get("salary") or "")
    )
    exp_ratio, exp_reasons = _experience_score(
        jd, float(prefs.get("years") or 0), int(prefs.get("degree", -1))
    )

    dimensions = {
        "tech": tech,
        "city": city_ratio if city_ratio is not None else 0.5,
        "salary": salary_ratio if salary_ratio is not None else 0.5,
        "experience": exp_ratio,
    }
    weights = dict(BASE_WEIGHTS)
    if city_ratio is None:
        weights.pop("city")
    if salary_ratio is None:
        weights.pop("salary")
    total_weight = sum(weights.values())
    weighted = sum(weights[key] * dimensions[key] for key in weights) / total_weight
    score = int(round(100 * weighted))

    reasons: list[str] = []
    if not skills:
        reasons.append("JD 未识别出明确技能，技能维度按中性计分")
    if missing_required:
        reasons.append("缺少必备技能：" + "、".join(missing_required[:6]))
    if missing_bonus:
        reasons.append("未体现加分技能：" + "、".join(missing_bonus[:6]))
    profile_only = [
        skill for skill in matched if evidence[skill] == PROFILE_EVIDENCE
    ]
    if profile_only:
        reasons.append(
            "以下技能只在自述中出现，缺少项目佐证：" + "、".join(profile_only[:6])
        )
    if tech >= 0.99 and skills and not missing_required:
        reasons.insert(0, f"核心技能全覆盖（{len(matched)}/{len(skills)}）")
    if city_reason:
        reasons.append(city_reason)
    if salary_reason:
        reasons.append(salary_reason)
    reasons.extend(exp_reasons)

    hard_blocked = False
    if prefs.get("hard_city") and city_ok is False:
        hard_blocked = True
        reasons.insert(0, f"硬条件未满足：只看 {prefs.get('city')}")
    if prefs.get("hard_salary") and salary_ok is False:
        hard_blocked = True
        reasons.insert(0, f"硬条件未满足：期望薪资 {prefs.get('salary')} 以上")

    degree_blocked = False
    edu_text = jd_education(jd)
    jd_degree = degree_rank(edu_text)
    user_degree = int(prefs.get("degree", -1))
    if (
        jd_degree >= 3
        and user_degree >= 0
        and user_degree < jd_degree
        and "本科" not in edu_text
    ):
        degree_blocked = True
        score = min(score, 35)
        reasons.insert(
            0,
            f"学历门槛：岗位要求 {edu_text}，当前是 "
            f"{DEGREE_LABELS.get(user_degree, '其他')}",
        )

    grad_year_blocked, grad_reason = _grad_year_blocked(jd, prefs)
    if grad_year_blocked:
        score = min(score, 35)
        reasons.insert(0, grad_reason)

    direction_blocked = False
    family = role_family(jd)
    gate = _direction_gate(jd, target_family)
    if gate:
        penalty, direction_reason = gate
        score = max(0, score - penalty)
        # 产品经理/产品运营是独立职能，不是 AI 应用开发；AI 应用产品等邻近岗仍只扣分。
        title_lower = str(jd.get("title") or "").lower()
        hard_product = family == "product" and any(
            word in title_lower for word in ("产品经理", "产品运营", "产品助理")
        )
        soft_direction = (family == "product" and not hard_product) or (
            family == "backend" and "ai" in title_lower
        )
        direction_blocked = not soft_direction
        reasons.insert(0, direction_reason)

    schedule_penalty, schedule_blocked, schedule_reason = _schedule_penalty(jd, prefs)
    if schedule_penalty:
        score = max(0, score - schedule_penalty)
    if schedule_reason:
        reasons.append(schedule_reason)

    cautious_floor = (
        AI_APP_CAUTIOUS_FLOOR
        if str(target_family or "").strip().lower() in {"ai_app", "ai-app", "app"}
        else 45.0
    )
    verdict, label = verdict_for(score, cautious_floor=cautious_floor)
    if hard_blocked:
        verdict, label = "avoid", "不建议"
    if direction_blocked:
        verdict, label = "avoid", "不建议"
    if degree_blocked:
        verdict, label = "avoid", "不建议"
    if grad_year_blocked:
        verdict, label = "avoid", "不建议"
    if schedule_blocked:
        verdict, label = "avoid", "不建议"

    return {
        "score": score,
        "verdict": verdict,
        "verdict_label": label,
        "role_family": family,
        "direction_blocked": direction_blocked,
        "schedule_blocked": schedule_blocked,
        "degree_blocked": degree_blocked,
        "grad_year_blocked": grad_year_blocked,
        "dimensions": {
            key: int(round(value * 100)) for key, value in dimensions.items()
        },
        "tech_coverage": int(round(tech * 100)),
        "matched_skills": matched,
        "missing_skills": missing_required,
        "missing_bonus_skills": missing_bonus,
        "reasons": reasons,
        "notes": reasons,
        "city_ok": city_ok,
        "salary_ok": salary_ok,
        "hard_blocked": hard_blocked,
        "evidence": {skill: round(value, 1) for skill, value in evidence.items()},
    }


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"[^\u4e00-\u9fffa-zA-Z0-9]", "", str(text or "")).lower()
    return {compact[index:index + 2] for index in range(len(compact) - 1)}


def _similar_lines(left: str, right: str) -> bool:
    left_grams, right_grams = _bigrams(left), _bigrams(right)
    if not left_grams or not right_grams:
        return False
    smaller = left_grams if len(left_grams) <= len(right_grams) else right_grams
    return len(left_grams & right_grams) / max(1, len(smaller)) >= 0.5


def _common_lines(groups: list[list[str]], threshold: int, limit: int) -> list[str]:
    """在多份 JD 里挑共性条目：被越多 JD 覆盖越靠前。"""
    candidates: list[tuple[int, int, str]] = []
    for group in groups:
        for line in group or []:
            text = str(line).strip()
            if not text:
                continue
            support = sum(
                1 for other in groups
                if any(_similar_lines(text, str(item)) for item in other or [])
            )
            candidates.append((support, len(text), text))
    ordered = sorted(candidates, key=lambda item: (-item[0], item[1]))
    result: list[str] = []
    seen: list[str] = []
    for support, _length, text in ordered:
        if support < threshold and result:
            continue
        if any(_similar_lines(text, item) for item in seen):
            continue
        seen.append(text)
        result.append(text)
        if len(result) >= limit:
            break
    return result


def build_family_jd(jds: list[dict]) -> dict:
    """由多个 JD 合成「岗位族主简历」的目标画像：取加权共性。"""
    jds = [jd for jd in jds if isinstance(jd, dict)]
    titles = [str(jd.get("title") or "").strip() for jd in jds if jd.get("title")]
    cities = [str(jd.get("city") or "").strip() for jd in jds if jd.get("city")]
    salaries = [str(jd.get("salary") or "").strip() for jd in jds if jd.get("salary")]

    skill_counter: Counter[str] = Counter()
    skill_order: dict[str, str] = {}
    for jd in jds:
        seen: set[str] = set()
        for item in jd.get("skills") or []:
            skill = str(item).strip()
            key = skill.lower()
            if not skill or key in seen:
                continue
            seen.add(key)
            skill_counter[key] += 1
            skill_order.setdefault(key, skill)
    threshold = max(1, math.ceil(len(jds) * 0.6)) if jds else 1
    common_skills = [
        skill_order[key] for key, count in skill_counter.most_common()
        if count >= threshold
    ]
    if not common_skills:
        common_skills = [
            skill_order[key] for key, _count in skill_counter.most_common(8)
        ]

    jd_years = [
        (parse_years(str(jd.get("experience") or "")), str(jd.get("experience") or ""))
        for jd in jds
    ]
    parsed_years = [(item[0], item[1]) for item in jd_years if item[0] is not None]
    experience = ""
    if parsed_years:
        experience = max(parsed_years, key=lambda item: item[0][0])[1]

    degrees = [
        (degree_rank(jd_education(jd)), jd_education(jd))
        for jd in jds
    ]
    parsed_degrees = [(rank, label) for rank, label in degrees if rank >= 0]
    education = ""
    if parsed_degrees:
        education = max(parsed_degrees, key=lambda item: item[0])[1]

    responsibilities = _common_lines(
        [list(jd.get("responsibilities") or []) for jd in jds], threshold, 8
    )
    requirements = _common_lines(
        [list(jd.get("requirements") or []) for jd in jds], threshold, 10
    )

    return {
        "title": Counter(titles).most_common(1)[0][0] if titles else "目标岗位族",
        "company": "",
        "city": Counter(cities).most_common(1)[0][0] if cities else "",
        "salary": Counter(salaries).most_common(1)[0][0] if salaries else "",
        "experience": experience,
        "education": education,
        "skills": common_skills[:12],
        "responsibilities": responsibilities,
        "requirements": requirements,
        "highlights": [],
        "family": {
            "jobs": len(jds),
            "titles": titles,
            "skill_weights": {
                skill_order[key]: count for key, count in skill_counter.most_common()
            },
        },
    }


__all__ = [
    "best_degree",
    "build_family_jd",
    "degree_rank",
    "detect_hard_filters",
    "parse_salary",
    "parse_years",
    "score_match",
    "skill_in_text",
    "verdict_for",
    "years_from_periods",
]
