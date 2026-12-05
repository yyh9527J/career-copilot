"""岗位 JD 的抓取、清洗与结构化解析。

- 抓取：HTTP 获取网页正文，用 decode_text 处理多编码 + clean_text 去标签；
- 解析：LLM 抽结构化画像，失败时用规则兜底（离线 demo 也能跑）；
- 安全：JD 文本一律放进 XML 标签当作不可信数据，防止提示注入。
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request

from career_copilot.analysis import (
    CITY_NAMES,
    EXPERIENCE_PATTERNS,
    SKILL_PATTERNS,
)
from career_copilot.config import Settings
from career_copilot.documents import decode_text
from career_copilot.intent import parse_json_object
from career_copilot.prompts import JD_PROMPT
from career_copilot.utils import clean_text

USER_AGENT = "Mozilla/5.0 (compatible; CareerCopilot/1.0; job description reader)"

# 招聘网站名，不能当作“公司名”写进简历
_JOB_BOARD_MARKS = (
    "boss直聘", "直聘", "智联", "前程无忧", "猎聘", "拉勾", "脉脉", "实习僧",
    "牛客", "58同城", "赶集", "大街网", "看准", "应届生求职", "海投网",
)
_SALARY_NOTICE = re.compile(
    r"\d+(?:\.\d+)?\s*[-~至到]\s*\d+(?:\.\d+)?\s*(?:[kK千万]|元)",
)


def is_job_board(name: str) -> bool:
    """判断是否为招聘网站名（而非真实雇主）。"""
    lowered = str(name or "").strip().lower()
    return any(mark in lowered for mark in _JOB_BOARD_MARKS)


def clean_job_title(title: str) -> str:
    """清洗搜索结果里的脏标题：去站点后缀、职位编号、「」括号和“招聘”尾巴。"""
    text = str(title or "").strip()
    if not text:
        return ""
    # 站点常用 "_公司招聘-站点" 拼接，主标题在下划线前
    if "_" in text:
        text = text.split("_", 1)[0]
    # 先去站点后缀，再去「」和“招聘”尾巴
    text = re.sub(
        r"[-—|·_\s]*(?:boss直聘|智联招聘|前程无忧|猎聘|拉勾|实习僧|牛客网?|58同城)\s*$",
        "", text, flags=re.IGNORECASE,
    )
    text = text.strip("「」『』【】[]（）() ")
    # 标题里常见不成对的「【」/「】」，统一去掉，避免出现半截括号
    text = re.sub(r"[「」『』【】]", "", text).strip()
    # 去掉职位编号，如 (A50681)
    text = re.sub(r"[（(]\s*[A-Za-z]{0,4}\d{3,}\s*[)）]", "", text)
    # 去掉结尾的站点营销词
    text = re.sub(r"[-—|·_\s]*(急招|热招|高薪|招聘)$", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" -—|·_")
    return text


def is_company_like(title: str) -> bool:
    """判断标题是否只是公司/页面名，而不是岗位名。"""
    text = str(title or "").strip()
    if not text:
        return False
    return bool(re.search(r"(有限公司|有限责任公司|集团|研究院|银行|科技)$", text))


def title_from_query(query: str) -> str:
    """从搜索词里兜底提取岗位方向，例如「北京 后端开发 实习」→「后端开发」。"""
    text = str(query or "").strip()
    for city in CITY_NAMES:
        text = text.replace(city, " ")
    text = re.sub(r"(实习|校招|社招|招聘|岗位|求职|全职|兼职)", " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" -—|·_")
    return text[:30] if 2 <= len(text) <= 30 else ""


def company_from_title(title: str) -> str:
    """从 "_水滴公司招聘-BOSS直聘" 这类标题里提取真实公司名。"""
    match = re.search(r"_([^_|·\-]{2,30}?)招聘", str(title or ""))
    return match.group(1).strip() if match else ""


def fetch_jd_text(url: str, settings: Settings | None = None) -> str:
    """抓取岗位详情页正文；失败时抛出可读异常，由调用方决定是否跳过。"""
    settings = settings or Settings()
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"不支持的 URL：{url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=settings.search_timeout) as response:
        raw = response.read()
    text, _encoding = decode_text(raw)
    cleaned = clean_text(text)
    if not cleaned:
        raise ValueError("网页正文为空")
    return cleaned[:settings.max_jd_chars]


def jd_fallback(text: str) -> dict:
    """规则兜底：从 JD 文本里抽取技能、经验、学历、职责条目。"""
    lowered = text.lower()
    skills = [
        name for name, patterns in SKILL_PATTERNS.items()
        if any(re.search(pattern, lowered, re.IGNORECASE) for pattern in patterns)
    ]

    experience = ""
    for label, pattern in EXPERIENCE_PATTERNS:
        if re.search(pattern, text):
            experience = label
            break

    education = ""
    for keyword in ("博士", "硕士", "研究生", "本科", "大专", "专科"):
        if keyword in text:
            education = keyword
            break

    lines = [line.strip(" -•·\t") for line in text.splitlines() if line.strip()]
    responsibilities: list[str] = []
    requirements: list[str] = []
    in_requirements = False
    for line in lines:
        if re.search(r"(任职要求|岗位要求|应聘要求|资格要求|你需要)", line):
            in_requirements = True
            continue
        if re.search(r"(岗位职责|工作内容|职责描述|你将负责)", line):
            in_requirements = False
            continue
        if len(line) < 8 or len(line) > 160:
            continue
        target = requirements if in_requirements else responsibilities
        if len(target) < 12:
            target.append(line)

    city = next((name for name in CITY_NAMES if name in text), "")
    salary_match = _SALARY_NOTICE.search(text)

    return {
        "title": "",
        "company": "",
        "city": city,
        "salary": salary_match.group(0).strip() if salary_match else "",
        "experience": experience,
        "education": education,
        "responsibilities": responsibilities[:8],
        "requirements": requirements[:12],
        "skills": skills[:15],
        "highlights": [],
    }


def parse_jd(text: str, llm=None, settings: Settings | None = None) -> dict:
    """把 JD 文本解析为结构化画像；任何异常都降级到规则解析。"""
    settings = settings or Settings()
    content = text[:settings.max_analyze_chars]
    if llm is not None:
        try:
            from career_copilot.structured import parse_structured_jd

            structured = parse_structured_jd(content, llm)
            if structured:
                return normalize_jd(structured, content)
        except Exception:  # noqa: BLE001 - 结构化失败后继续走原解析
            pass
        try:
            from langchain_core.messages import HumanMessage

            response = llm.invoke([HumanMessage(content=JD_PROMPT.format(content=content))])
            parsed = parse_json_object(response)
            if parsed:
                return normalize_jd(parsed, content)
        except Exception:  # noqa: BLE001 - 解析失败降级
            pass
    return normalize_jd(jd_fallback(content), content)


def normalize_jd(data: dict, raw_text: str = "") -> dict:
    """统一字段类型与长度，避免 LLM 输出脏数据污染下游。"""
    def as_list(value, limit: int) -> list[str]:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()][:limit]

    def as_str(value) -> str:
        return str(value).strip() if value is not None else ""

    normalized = {
        "title": clean_job_title(as_str(data.get("title"))),
        "company": as_str(data.get("company")),
        "city": as_str(data.get("city")),
        "salary": as_str(data.get("salary")),
        "experience": as_str(data.get("experience")),
        "education": as_str(data.get("education")),
        "responsibilities": as_list(data.get("responsibilities"), 8),
        "requirements": as_list(data.get("requirements"), 12),
        "skills": as_list(data.get("skills"), 15),
        "highlights": as_list(data.get("highlights"), 8),
    }
    # 原始 JD 文本也保留一份，供导出与人工核对
    if raw_text:
        normalized["raw_text"] = raw_text[:12000]
    return normalized


def jd_from_row(row: dict, llm=None, settings: Settings | None = None,
                fetch: bool = True) -> dict:
    """把一条搜索结果变成 JD 画像：优先抓正文，失败则用标题+摘要。

    fetch=False 时只用标题/摘要做规则抽取（不联网、不调模型），
    供搜索阶段的轻量匹配使用；用户选定岗位后再抓正文做完整解析。
    """
    settings = settings or Settings()
    jd_text = ""
    url = str(row.get("url") or "")
    if fetch and url:
        try:
            jd_text = fetch_jd_text(url, settings)
        except (urllib.error.URLError, ValueError, OSError, TimeoutError):
            jd_text = ""

    if not jd_text:
        jd_text = "\n".join(
            str(row.get(key) or "") for key in ("title", "summary", "snippet")
        )

    profile = parse_jd(jd_text, llm, settings)
    raw_title = str(row.get("title") or "")
    title = clean_job_title(profile.get("title") or raw_title)
    if not title or is_company_like(title) or "/companys/" in url:
        title = title_from_query(str(row.get("query") or "")) or "目标岗位"
    profile["title"] = title
    site_name = str(row.get("site_name") or "").strip()
    company = str(profile.get("company") or "").strip()
    # 公司名不能是招聘网站：优先从标题里的“_XX公司招聘”提取，其次用非站点的 site_name
    if not company or is_job_board(company):
        company = company_from_title(raw_title) or ("" if is_job_board(site_name) else site_name)
    profile["company"] = company
    profile["url"] = url
    profile["source"] = str(row.get("source") or "")
    profile["external_id"] = str(row.get("external_id") or "")
    profile["relevance_score"] = row.get("relevance_score", 0)
    return profile


__all__ = ["fetch_jd_text", "jd_fallback", "jd_from_row", "normalize_jd", "parse_jd"]