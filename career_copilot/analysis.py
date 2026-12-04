"""搜索结果的领域分析与纯统计逻辑：不依赖模型、网络或数据库。

在通用统计之上，增加面向求职场景的领域抽取：技能词频、薪资区间、
城市、经验、学历。所有字段都从标题/摘要中正则抽取，不编造来源未提供的值。
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

# 技能词典：按「标准名 -> 匹配词列表」组织，避免 python/Python 重复计数
SKILL_PATTERNS: dict[str, list[str]] = {
    "Python": [r"\bpython\b"],
    "Java": [r"\bjava\b(?!script)", r"java\s*开发"],
    "JavaScript": [r"\bjavascript\b", r"\bjs\b"],
    "TypeScript": [r"\btypescript\b", r"\bts\b"],
    "Go": [r"\bgolang\b", r"\bgo\s*语言\b"],
    "C++": [r"c\+\+"],
    "SQL": [r"\bsql\b", r"数据库查询"],
    "MySQL": [r"\bmysql\b"],
    "Redis": [r"\bredis\b"],
    "Docker": [r"\bdocker\b"],
    "Kubernetes": [r"\bk8s\b", r"\bkubernetes\b"],
    "机器学习": [r"机器学习", r"machine\s*learning"],
    "深度学习": [r"深度学习", r"deep\s*learning"],
    "数据分析": [r"数据分析"],
    "React": [r"\breact\b"],
    "Vue": [r"\bvue\b"],
    "Node.js": [r"node\.?js"],
    "Git": [r"\bgit\b"],
    "Linux": [r"\blinux\b"],
    "Spark": [r"\bspark\b"],
    "Hadoop": [r"\bhadoop\b"],
}

CITY_NAMES = [
    "北京", "上海", "广州", "深圳", "杭州", "南京", "成都", "武汉", "西安", "苏州",
    "重庆", "天津", "长沙", "郑州", "合肥", "青岛", "大连", "厦门", "福州", "济南",
]

EXPERIENCE_PATTERNS = [
    ("应届/在校", r"应届|在校|实习生|实习"),
    ("1年以内", r"1\s*年以内|一年以内"),
    ("1-3年", r"1[-~至]3\s*年|1-3年|两年经验|2\s*年经验"),
    ("3-5年", r"3[-~至]5\s*年|三年以上"),
    ("5年以上", r"5\s*年以上|五年以上"),
]

EDUCATION_PATTERNS = [
    ("本科", r"本科"),
    ("硕士", r"硕士|研究生"),
    ("博士", r"博士"),
    ("大专", r"大专|专科"),
]


def _parsed_date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _row_text(row: dict) -> str:
    """拼出可用于抽取的文本：标题权重最高，放最前面。"""
    return " ".join(
        str(row.get(key) or "")
        for key in ("title", "snippet", "summary")
    )


def extract_skills(rows: list[dict]) -> Counter:
    """统计技能词频：每条记录同一技能只计一次。"""
    counter: Counter = Counter()
    for row in rows:
        text = _row_text(row)
        for skill, patterns in SKILL_PATTERNS.items():
            if any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns):
                counter[skill] += 1
    return counter


def extract_cities(rows: list[dict]) -> Counter:
    counter: Counter = Counter()
    for row in rows:
        text = _row_text(row)
        for city in CITY_NAMES:
            if city in text:
                counter[city] += 1
    return counter


def extract_experience(rows: list[dict]) -> Counter:
    counter: Counter = Counter()
    for row in rows:
        text = _row_text(row)
        for label, pattern in EXPERIENCE_PATTERNS:
            if re.search(pattern, text):
                counter[label] += 1
    return counter


def extract_education(rows: list[dict]) -> Counter:
    counter: Counter = Counter()
    for row in rows:
        text = _row_text(row)
        for label, pattern in EDUCATION_PATTERNS:
            if re.search(pattern, text):
                counter[label] += 1
    return counter


_SALARY_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*[-~至到]\s*(\d+(?:\.\d+)?)\s*[kK千]", re.IGNORECASE)
_SALARY_SINGLE = re.compile(r"(\d+(?:\.\d+)?)\s*[kK千]\s*(?:以上|起)?", re.IGNORECASE)
_SALARY_YUAN = re.compile(r"(\d{4,6})\s*[-~至到]\s*(\d{4,6})\s*元", re.IGNORECASE)


def extract_salary(rows: list[dict]) -> dict:
    """抽取薪资区间，只统计来源明确给出的数字，缺失不按 0 计算。"""
    lows: list[float] = []
    highs: list[float] = []
    for row in rows:
        text = _row_text(row)
        match = _SALARY_RANGE.search(text)
        if match:
            lows.append(float(match.group(1)))
            highs.append(float(match.group(2)))
            continue
        match = _SALARY_YUAN.search(text)
        if match:
            lows.append(float(match.group(1)) / 1000)
            highs.append(float(match.group(2)) / 1000)
            continue
        match = _SALARY_SINGLE.search(text)
        if match:
            value = float(match.group(1))
            lows.append(value)
            highs.append(value)
    if not lows:
        return {"count": 0, "min": 0, "max": 0, "avg_low": 0, "avg_high": 0}
    return {
        "count": len(lows),
        "min": round(min(lows), 1),
        "max": round(max(highs), 1),
        "avg_low": round(sum(lows) / len(lows), 1),
        "avg_high": round(sum(highs) / len(highs), 1),
    }


def summarize(rows: list[dict]) -> dict:
    sites = Counter(row.get("site_name") or "未知站点" for row in rows)
    sources = Counter(row.get("source") or "未知来源" for row in rows)
    categories = Counter(row.get("category") or "general" for row in rows)
    dated_rows = [row for row in rows if row.get("published_at")]
    parsed_dates = [
        (parsed.timestamp(), row["published_at"])
        for row in dated_rows
        if (parsed := _parsed_date(row["published_at"])) is not None
    ]
    return {
        "total": len(rows),
        "sources": sources,
        "sites": sites,
        "categories": categories,
        "published": len(dated_rows),
        "earliest_published": min(parsed_dates)[1] if parsed_dates else "",
        "latest_published": max(parsed_dates)[1] if parsed_dates else "",
        "skills": extract_skills(rows),
        "cities": extract_cities(rows),
        "experience": extract_experience(rows),
        "education": extract_education(rows),
        "salary": extract_salary(rows),
    }


def build_analysis_rows(rows: list[dict], query: str, category: str) -> list[list]:
    """整理为类别、名称、数值、说明四列，方便 Excel 直接打开。"""
    summary = summarize(rows)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    coverage = round(summary["published"] / summary["total"] * 100, 1) if rows else 0
    result = [
        ["总览", "结果总数", summary["total"], f"查询：{query}；生成时间：{generated_at}"],
        ["总览", "来源数量", len(summary["sources"]), f"结果分类：{category}"],
        ["总览", "网站数量", len(summary["sites"]), "按 site_name 统计"],
        [
            "总览", "含发布时间的记录", summary["published"],
            f"发布时间覆盖率 {coverage}%；缺失时间不按 0 或当前时间补写",
        ],
    ]
    if summary["earliest_published"]:
        result.append(
            [
                "总览", "可解析发布时间范围",
                f"{summary['earliest_published']} 至 {summary['latest_published']}",
                "仅统计来源实际提供且可解析的发布时间",
            ]
        )

    # 技能词频：求职场景最有价值的一列
    for name, value in summary["skills"].most_common(15):
        result.append(["技能", name, value, "在标题/摘要中出现的记录数（每条最多计一次）"])

    salary = summary["salary"]
    if salary["count"]:
        result.append([
            "薪资", "薪资区间(k/月)", f"{salary['min']}-{salary['max']}",
            f"覆盖 {salary['count']} 条明确给出薪资的记录；平均 {salary['avg_low']}-{salary['avg_high']}",
        ])

    for name, value in summary["cities"].most_common(10):
        result.append(["城市", name, value, "在标题/摘要中出现的记录数"])
    for name, value in summary["experience"].most_common():
        result.append(["经验要求", name, value, "按关键词匹配，可能一条命中多类"])
    for name, value in summary["education"].most_common():
        result.append(["学历要求", name, value, "按关键词匹配，可能一条命中多类"])
    for name, value in summary["sources"].most_common():
        result.append(["数据来源", name, value, "结果数；完整 URL 见 results.json"])
    for name, value in summary["categories"].most_common():
        result.append(["结果分类", name, value, "结果数"])
    for name, value in summary["sites"].most_common(10):
        result.append(["主要站点", name, value, "结果数"])
    return result
