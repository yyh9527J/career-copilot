"""正规招聘站点白名单：识别、分级、加权与可点击链接校验。

用户要求搜索"倾向正规地址"（BOSS直聘、智联招聘、牛客、实习僧等），
本模块提供三件事：
1. 按域名（兼容 siteName 中文名）识别来源，给出 trusted / known / unknown 分级；
2. 为排序提供站点加权，噪声站点（文库/百科/简历模板站）降权；
3. 保证每条结果都带可点击的 http(s) 链接，并把完整 URL 显式写入 source_link。

纯函数实现，不依赖网络与模型。
"""

from __future__ import annotations

import urllib.parse

# 用户点名 + 主流正规招聘平台 + 大厂校招官网
TRUSTED_JOB_SITES = [
    {"domain": "zhipin.com", "name": "BOSS直聘",
     "search_url": "https://www.zhipin.com/web/geek/job?query={query}"},
    {"domain": "zhaopin.com", "name": "智联招聘",
     "search_url": "https://sou.zhaopin.com/?kw={query}"},
    {"domain": "nowcoder.com", "name": "牛客网",
     "search_url": "https://www.nowcoder.com/jobs?query={query}"},
    {"domain": "shixiseng.com", "name": "实习僧",
     "search_url": "https://www.shixiseng.com/interns?k={query}"},
    {"domain": "liepin.com", "name": "猎聘",
     "search_url": "https://www.liepin.com/zhaopin/?key={query}"},
    {"domain": "51job.com", "name": "前程无忧",
     "search_url": "https://we.51job.com/pc/search?keyword={query}"},
    {"domain": "lagou.com", "name": "拉勾网",
     "search_url": "https://www.lagou.com/wn/jobs?kd={query}"},
    {"domain": "join.qq.com", "name": "腾讯校招",
     "search_url": "https://join.qq.com/"},
    {"domain": "jobs.bytedance.com", "name": "字节跳动校招",
     "search_url": "https://jobs.bytedance.com/campus"},
    {"domain": "talent.alibaba.com", "name": "阿里巴巴校招",
     "search_url": "https://talent.alibaba.com/"},
    {"domain": "campus.baidu.com", "name": "百度校招",
     "search_url": "https://talent.baidu.com/jobs/list"},
]

# 明显不是岗位发布页的信息源：文库、百科、问答、简历模板下载站等
LOW_QUALITY_DOMAINS = [
    "wenku.baidu.com", "baike.baidu.com", "zhidao.baidu.com", "doc.baidu.com",
    "docin.com", "doc88.com", "book118.com", "360doc.com", "doc.qkld.net",
    "jianli.com", "muban.com", "wordmuban.com",
]
LOW_QUALITY_KEYWORDS = ["jianli", "resume", "muban", "wenku", "baike", "wendang"]

# 站点分级权重：可信站点显著加权，低质信息源降权
TRUSTED_BONUS = 0.35
LOW_QUALITY_PENALTY = -0.30

CHINESE_SITE_NAMES = {
    "boss直聘": "BOSS直聘", "boss": "BOSS直聘", "智联": "智联招聘",
    "牛客": "牛客网", "实习僧": "实习僧", "猎聘": "猎聘",
    "前程无忧": "前程无忧", "51job": "前程无忧", "拉勾": "拉勾网",
}


def normalize_host(url: str) -> str:
    """提取主机名，去掉常见移动端 / www 前缀。"""
    try:
        host = (urllib.parse.urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return ""
    for prefix in ("www.", "m.", "mobile.", "wap."):
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    return host


def _match_trusted(host: str) -> dict | None:
    for site in TRUSTED_JOB_SITES:
        domain = site["domain"]
        if host == domain or host.endswith("." + domain):
            return site
    return None


def _match_chinese_name(site_name: str) -> dict | None:
    lowered = (site_name or "").lower()
    for keyword, label in CHINESE_SITE_NAMES.items():
        if keyword in lowered:
            for site in TRUSTED_JOB_SITES:
                if site["name"] == label:
                    return site
    return None


def _is_low_quality(host: str, site_name: str, title: str) -> bool:
    if any(host == d or host.endswith("." + d) for d in LOW_QUALITY_DOMAINS):
        return True
    if any(keyword in host for keyword in LOW_QUALITY_KEYWORDS):
        return True
    combined = f"{site_name} {title}".lower()
    return any(keyword in combined for keyword in ("简历模板", "简历下载", "范文大全", "模板下载"))


def _is_university_career(url: str, site_name: str, title: str) -> bool:
    """高校就业网/校招信息页也算正规来源，避免“正规招聘站”把校招全滤掉。"""
    host = normalize_host(url)
    if not host.endswith(".edu.cn"):
        return False
    try:
        path = urllib.parse.urlsplit(url).path.lower()
    except ValueError:
        path = ""
    combined = f"{site_name} {title} {path}".lower()
    return any(keyword in combined for keyword in (
        "career", "job", "jobs", "recruit", "teachin", "campus",
        "employment", "就业", "招聘", "校招", "实习",
    ))


def site_info(url: str, site_name: str = "", title: str = "") -> dict:
    """返回一条结果的来源分级信息。"""
    host = normalize_host(url)
    trusted = _match_trusted(host) or _match_chinese_name(site_name)
    if trusted:
        tier, label, bonus = "trusted", trusted["name"], TRUSTED_BONUS
    elif _is_university_career(url, site_name, title):
        tier, label, bonus = "trusted", "高校就业网", TRUSTED_BONUS
    elif _is_low_quality(host, site_name, title):
        tier, label, bonus = "low_quality", site_name or host or "未知来源", LOW_QUALITY_PENALTY
    elif host:
        tier, label, bonus = "unknown", site_name or host, 0.0
    else:
        tier, label, bonus = "unknown", site_name or "未知来源", 0.0
    return {
        "site_domain": host,
        "site_label": label,
        "site_tier": tier,
        "is_trusted": tier == "trusted",
        "site_bonus": bonus,
    }


def valid_url(url: str) -> bool:
    """只允许 http/https，防止 javascript: / data: 混入可点击链接。"""
    try:
        parts = urllib.parse.urlsplit(str(url).strip())
    except ValueError:
        return False
    return parts.scheme.lower() in {"http", "https"} and bool(parts.netloc)


def annotate_results(rows: list[dict]) -> list[dict]:
    """过滤无合法链接的结果，并补齐站点分级与显式链接字段。

    每条结果必须带可点击出处链接；没有链接或协议非法的记录直接丢弃，
    避免前端出现点不开的卡片，也避免把 javascript: 之类的内容渲染成 href。
    """
    annotated: list[dict] = []
    for row in rows or []:
        url = str(row.get("url") or "").strip()
        if not valid_url(url):
            continue
        enriched = dict(row)
        enriched["url"] = url
        enriched["source_link"] = url
        enriched["display_url"] = str(row.get("display_url") or "").strip() or url
        enriched.update(site_info(url, str(row.get("site_name") or ""),
                                  str(row.get("title") or "")))
        annotated.append(enriched)
    return annotated


def trusted_queries(query: str, count: int = 2) -> list[str]:
    """生成站点定向查询词（追加中文站名，比 site: 语法兼容性更好）。"""
    if count <= 0:
        return []
    return [f"{query} {site['name']}" for site in TRUSTED_JOB_SITES[:max(0, count)]]


def site_search_url(site: dict, query: str) -> str:
    """把搜索词填进站点站内搜索页模板；用于 demo 的可点击链接。"""
    encoded = urllib.parse.quote(query, safe="")
    return site["search_url"].format(query=encoded)


def all_trusted_sites() -> list[dict]:
    return [{"domain": s["domain"], "name": s["name"]} for s in TRUSTED_JOB_SITES]


__all__ = [
    "TRUSTED_JOB_SITES", "all_trusted_sites", "annotate_results", "normalize_host",
    "site_info", "site_search_url", "trusted_queries", "valid_url",
]
