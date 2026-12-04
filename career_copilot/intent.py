"""用户自然语言描述 -> 搜索关键词（两阶段：先确认，再搜索）。

支持两条路径：
1. 用户直接给出关键词 → looks_like_keywords 判定为 direct，直接进入确认；
2. 用户给一段自然语言描述 → LLM / 规则解读出关键词，交给用户确认或编辑。

确认由外层交互（Web / CLI）完成：prepare_keywords 只产出候选，不搜索；
confirm_keywords 把用户确认后的关键词固化成搜索参数，搜索阶段严格按它执行。
"""

from __future__ import annotations

import json
import re

from career_copilot.config import Settings
from career_copilot.prompts import INTENT_PROMPT
from career_copilot.utils import content_text, parse_int

CITY_RE = re.compile(
    r"(北京|上海|广州|深圳|杭州|成都|南京|武汉|西安|重庆|苏州|天津|长沙|郑州|合肥|青岛|厦门|大连|宁波|福州|济南|东莞|佛山|珠海|无锡)"
)
FRESHNESS_MAP = {
    "今天": "oneDay", "近一天": "oneDay", "24小时": "oneDay",
    "一周": "oneWeek", "近一周": "oneWeek", "7天": "oneWeek",
    "一个月": "oneMonth", "近一月": "oneMonth", "30天": "oneMonth",
    "一年": "oneYear", "今年": "oneYear",
}
ROLE_WORDS = re.compile(
    r"(校招|校园招聘|实习|应届|社招|后端|前端|全栈|算法|数据分析|数据开发|产品|运营|测试|运维|"
    r"Java|Python|Go|C\+\+|JavaScript|TypeScript|React|Vue|Node|机器学习|深度学习|AI|"
    r"开发工程师|软件工程师|工程师|专员|管培生)"
)


def _loads_json(text: str):
    """尝试解析 JSON；失败时再去掉常见的尾逗号重试一次。"""
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        pass
    try:
        cleaned = re.sub(r",(\s*[}\]])", r"\1", text)
        return json.loads(cleaned)
    except (ValueError, TypeError):
        return None


def parse_json_object(content) -> dict:
    """从模型输出里抽取第一个 JSON 对象，失败返回空字典。"""
    text = content_text(content).strip()
    # 去掉 markdown 代码围栏（可能出现在任意位置）
    text = re.sub(r"```(?:json|JSON)?", "", text)
    start = text.find("{")
    if start < 0:
        return {}
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                data = _loads_json(text[start:index + 1])
                return data if isinstance(data, dict) else {}
    return {}


def normalize_request(data: dict, settings: Settings, fallback_text: str = "") -> dict:
    """归一化为搜索参数，并做范围校验。"""
    query = str(data.get("query") or "").strip()
    if not query:
        query = fallback_text.strip()

    city = str(data.get("city") or "").strip()
    if not city:
        match = CITY_RE.search(fallback_text)
        city = match.group(1) if match else ""

    category = str(data.get("category") or "jobs").strip().lower()
    if category not in {"jobs", "products", "general"}:
        category = "jobs"

    freshness = str(data.get("freshness") or "noLimit").strip()
    if freshness not in {"noLimit", "oneDay", "oneWeek", "oneMonth", "oneYear"}:
        for key, value in FRESHNESS_MAP.items():
            if key in fallback_text:
                freshness = value
                break
        else:
            freshness = "noLimit"

    limit = parse_int(data.get("limit"))
    if limit is None:
        limit = settings.search_default_limit
    limit = max(1, min(settings.search_max_limit, limit))

    return {
        "query": query[:200],
        "category": category,
        "limit": limit,
        "freshness": freshness,
        "city": city,
    }


def rule_request(text: str, settings: Settings) -> dict:
    """不用大模型时的关键词兜底：提取城市 + 岗位词，拼成查询词。"""
    city_match = CITY_RE.search(text)
    city = city_match.group(1) if city_match else ""
    roles = ROLE_WORDS.findall(text)
    core = " ".join(dict.fromkeys(roles)) if roles else text.strip()
    query = " ".join(part for part in (city, core) if part).strip() or text.strip()
    freshness = "noLimit"
    for key, value in FRESHNESS_MAP.items():
        if key in text:
            freshness = value
            break
    return normalize_request(
        {"query": query, "city": city, "freshness": freshness}, settings, text
    )


def parse_user_request(text: str, llm=None, settings: Settings | None = None) -> dict:
    """解析用户描述；LLM 解析失败或无 LLM 时用规则兜底。"""
    settings = settings or Settings()
    parsed: dict = {}
    if llm is not None:
        try:
            from langchain_core.messages import HumanMessage

            response = llm.invoke([HumanMessage(content=INTENT_PROMPT.format(text=text))])
            parsed = parse_json_object(response)
        except Exception:  # noqa: BLE001 - 解析失败必须降级而不是中断
            parsed = {}
    if not parsed.get("query"):
        return rule_request(text, settings)
    return normalize_request(parsed, settings, text)


# 明显是「一句话描述」而不是关键词的叙述性表达
NARRATIVE_RE = re.compile(
    r"(我想|我要|帮我|请帮|希望|打算|想找|找一?份|找一个|推荐|看看|有没有|"
    r"适合我|毕业后|最近|目前在|我是|想投|求|能给|哪些)"
)
PUNCTUATION = "，。！？；、,.!?;：:"
TOKEN_RE = re.compile(r"[A-Za-z0-9+#.]{2,}|[\u4e00-\u9fa5]{2,8}")


def looks_like_keywords(text: str) -> bool:
    """判断输入本身是否就是关键词（短、无叙述词、无句读）。"""
    value = (text or "").strip()
    if not value or len(value) > 40:
        return False
    if any(char in value for char in PUNCTUATION):
        return False
    return not bool(NARRATIVE_RE.search(value))


def keyword_tokens(query: str) -> list[str]:
    """拆出关键词条目，供前端以标签形式展示、点击替换。"""
    seen: dict[str, None] = {}
    for token in TOKEN_RE.findall(query or ""):
        seen.setdefault(token, None)
    return list(seen)


def prepare_keywords(description: str, llm=None,
                     settings: Settings | None = None) -> dict:
    """第一阶段：只解读关键词，不搜索。

    - 用户直接给关键词 → source=direct；
    - 用户给自然语言描述 → LLM / 规则解读，source=parsed。
    返回的 request 是候选参数，必须经用户确认后才用于搜索。
    """
    settings = settings or Settings()
    text = (description or "").strip()
    if not text:
        raise ValueError("请提供求职描述或关键词")
    if looks_like_keywords(text):
        request = normalize_request({"query": text}, settings, text)
        source = "direct"
    else:
        request = parse_user_request(text, llm, settings)
        source = "parsed"
    query = str(request["query"])
    return {
        "source": source,
        "keywords": query,
        "request": request,
        "tokens": keyword_tokens(query),
    }


def confirm_keywords(keywords: str, description: str = "",
                     settings: Settings | None = None,
                     base_request: dict | None = None) -> dict:
    """第二阶段：把用户确认（可能已编辑）的关键词固化成搜索参数。

    city / freshness / 岗位筛选会参考确认词、原始描述与 /run 提交的筛选条件；
    搜索阶段严格使用这里返回的 query。
    """
    settings = settings or Settings()
    value = (keywords or "").strip()
    if not value:
        raise ValueError("确认的关键词不能为空")
    data: dict = {"query": value}
    for key in ("category", "limit", "freshness", "city"):
        if base_request and key in base_request and base_request[key] not in (None, ""):
            data[key] = base_request[key]

    # 筛选条件：期望岗位 / 城市并入搜索词（若尚未出现），用于召回更贴合的岗位
    filter_role = str((base_request or {}).get("filter_role") or "").strip()
    filter_city = str((base_request or {}).get("filter_city") or data.get("city") or "").strip()
    extras: list[str] = []
    if filter_city and filter_city not in value:
        extras.append(filter_city)
    if filter_role and filter_role not in value:
        extras.append(filter_role)
    # 求职意向（薪资/到岗时间）只写入简历，不并入搜索词
    if extras:
        value = f"{' '.join(extras)} {value}".strip()
        data["query"] = value
    if filter_city:
        data["city"] = filter_city

    fallback = f"{value} {description or ''}".strip()
    return normalize_request(data, settings, fallback)


__all__ = [
    "confirm_keywords", "keyword_tokens", "looks_like_keywords",
    "normalize_request", "parse_json_object", "parse_user_request",
    "prepare_keywords", "rule_request",
]
