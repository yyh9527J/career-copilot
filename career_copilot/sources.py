"""通用网页数据源：博查、Tavily、Serper 与明确标识的离线演示数据。"""

import hashlib
import json
import urllib.parse
import urllib.request

from career_copilot.config import Settings
from career_copilot.trusted_sites import TRUSTED_JOB_SITES, site_search_url
from career_copilot.utils import clean_text, now_text

BOCHA_API_URL = "https://api.bochaai.com/v1/web-search"
RESULT_SUFFIXES = ["相关信息汇总", "热门网页推荐", "实用资料参考", "最新内容摘录", "相关结果精选"]


def _demo_marker(url: str, index: int) -> str:
    """给同一站点的多条 demo 结果加唯一参数，保证 URL 去重不互相覆盖。"""
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}cc_demo={index}"


def stable_external_id(url: str) -> str:
    """基于规范化 URL 生成稳定 ID。

    博查返回的 `id` 是 `#WebPages.0` 这类位置编号，同一 URL 在不同查询/排名下
    会得到不同 ID，导致去重失效、跨查询互相覆盖。这里统一用 URL 的 sha256，
    去掉 fragment、utm 追踪参数和末尾斜杠，保证同一网页始终映射到同一 ID。
    """
    parsed = urllib.parse.urlsplit(url.strip())
    query_pairs = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if not key.lower().startswith("utm_")
    ]
    normalized = urllib.parse.urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/") or "/",
            urllib.parse.urlencode(query_pairs),
            "",
        )
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def demo_results(query: str, category: str = "general", limit: int = 10) -> list[dict]:
    """生成离线合成结果。

    与早期版本不同，demo 的 URL 指向正规招聘站的**站内搜索页**（真实可点击），
    而不是不存在的 demo.local 假地址；标题与摘要明确标注「离线演示」，
    避免把合成数据误当成真实岗位。这样离线模式下也能验证链接跳转与站点分级。
    """
    query = query.strip() or "通用搜索"
    limit = max(1, min(int(limit), 50))
    slug = hashlib.sha1(f"{category}:{query}".encode()).hexdigest()[:10]
    fetched_at = now_text()
    results = []
    for index in range(limit):
        site = TRUSTED_JOB_SITES[index % len(TRUSTED_JOB_SITES)]
        title = f"【离线演示】{query} · {site['name']} 岗位示例 {index + 1}"
        url = _demo_marker(site_search_url(site, query), index + 1)
        snippet = (
            f"这是「{query}」的第 {index + 1} 条离线演示数据，不代表真实岗位。"
            f"点击链接会打开 {site['name']} 的站内搜索页。"
        )
        raw = {"demo": True, "slug": slug, "title": title, "url": url, "snippet": snippet}
        results.append(
            {
                "source": "demo",
                "external_id": stable_external_id(url),
                "category": category,
                "query": query,
                "title": title,
                "url": url,
                "site_name": site["name"],
                "snippet": snippet,
                "summary": "离线演示数据：仅用于验证搜索、链接、导出与简历流程，未访问真实招聘接口。",
                "published_at": "",
                "fetched_at": fetched_at,
                "raw_json": json.dumps(raw, ensure_ascii=False),
            }
        )
    return results


def bocha_search(
    query: str,
    category: str,
    limit: int,
    freshness: str,
    settings: Settings,
) -> list[dict]:
    """调用博查网页搜索，保留来源字段与单条原始响应，不生成缺失信息。"""
    if not settings.bocha_api_key.strip():
        raise ValueError("未配置 BOCHA_API_KEY，无法使用真实网页搜索")

    body = json.dumps(
        {"query": query, "freshness": freshness, "summary": True, "count": limit},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        BOCHA_API_URL,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {settings.bocha_api_key.strip()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "general-search-agent/0.1",
        },
    )
    with urllib.request.urlopen(request, timeout=settings.search_timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        payload = json.loads(response.read().decode(charset, errors="replace"))

    if not isinstance(payload, dict):
        raise TypeError("博查接口响应不是 JSON 对象")
    code = payload.get("code")
    if code is not None and str(code) != "200":
        message = clean_text(payload.get("msg")) or "未提供错误信息"
        raise ValueError(f"博查接口返回错误 code={code}：{message}")
    # 官方响应为 {code, msg, data:{webPages:{value:[...]}}}，同时兼容直接返回 webPages 的形式
    container = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    web_pages = container.get("webPages")
    items = web_pages.get("value") if isinstance(web_pages, dict) else None
    if not isinstance(items, list):
        raise TypeError("博查接口响应缺少 data.webPages.value 列表")

    fetched_at = now_text()
    results = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        title = clean_text(item.get("name"))
        url = clean_text(item.get("url"))
        if not title or not url:
            continue
        external_id = stable_external_id(url)
        if external_id in seen:
            continue
        seen.add(external_id)
        snippet = clean_text(item.get("snippet"))
        summary = clean_text(item.get("summary"))
        # 博查在 summary=True 时 summary 常与 snippet 完全相同，去重避免正文重复
        if summary == snippet:
            summary = ""
        results.append(
            {
                "source": "bocha",
                "external_id": external_id,
                "category": category,
                "query": query,
                "title": title,
                "url": url,
                "site_name": clean_text(item.get("siteName"))
                or urllib.parse.urlparse(url).netloc,
                "snippet": snippet,
                "summary": summary,
                "published_at": clean_text(item.get("datePublished")),
                "fetched_at": fetched_at,
                # 补全原始字段：缓存页、最后抓取时间、语言等，用于后续质量判断
                "display_url": clean_text(item.get("displayUrl")),
                "cached_page_url": clean_text(item.get("cachedPageUrl")),
                "last_crawled_at": clean_text(item.get("dateLastCrawled")),
                "language": clean_text(item.get("language")),
                "is_navigational": bool(item.get("isNavigational")),
                "is_family_friendly": bool(item.get("isFamilyFriendly")),
                "raw_json": json.dumps(item, ensure_ascii=False),
            }
        )
    if not results:
        raise ValueError("博查接口没有返回包含标题和完整 URL 的网页结果")
    return results


def _post_search_json(url: str, body: dict, headers: dict, settings: Settings,
                      label: str) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={**headers, "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.search_timeout) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            payload = json.loads(response.read().decode(charset, errors="replace"))
    except Exception as exc:
        raise ValueError(f"{label} 搜索请求失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise TypeError(f"{label} 接口响应不是 JSON 对象")
    return payload


def _normalize_search_items(items: list, source: str, query: str, category: str,
                            url_key: str = "url") -> list[dict]:
    fetched_at = now_text()
    results = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        title = clean_text(item.get("title"))
        url = clean_text(item.get(url_key))
        if not title or not url:
            continue
        external_id = stable_external_id(url)
        if external_id in seen:
            continue
        seen.add(external_id)
        snippet = clean_text(item.get("content") or item.get("snippet"))
        results.append({
            "source": source,
            "external_id": external_id,
            "category": category,
            "query": query,
            "title": title,
            "url": url,
            "site_name": urllib.parse.urlparse(url).netloc,
            "snippet": snippet,
            "summary": "",
            "published_at": clean_text(item.get("published_date") or item.get("date")),
            "fetched_at": fetched_at,
            "raw_json": json.dumps(item, ensure_ascii=False),
        })
    return results


def tavily_search(query: str, category: str, limit: int, freshness: str,
                  settings: Settings) -> list[dict]:
    """调用 Tavily Search API，并转换为统一搜索结果结构。"""
    if not settings.tavily_api_key.strip():
        raise ValueError("未配置 TAVILY_API_KEY，无法使用 Tavily 搜索")
    body = {
        "api_key": settings.tavily_api_key.strip(),
        "query": query,
        "max_results": limit,
        "search_depth": "basic",
        "include_answer": False,
    }
    time_range = {"oneDay": "day", "oneWeek": "week", "oneMonth": "month", "oneYear": "year"}
    if freshness in time_range:
        body["time_range"] = time_range[freshness]
    payload = _post_search_json(
        "https://api.tavily.com/search", body, {"User-Agent": "career-copilot/1.0"},
        settings, "Tavily",
    )
    items = payload.get("results")
    if not isinstance(items, list):
        detail = clean_text(payload.get("detail") or payload.get("error"))
        raise ValueError(f"Tavily 接口响应缺少 results 列表{('：' + detail) if detail else ''}")
    results = _normalize_search_items(items, "tavily", query, category)
    if not results:
        raise ValueError("Tavily 接口没有返回包含标题和完整 URL 的网页结果")
    return results


def serper_search(query: str, category: str, limit: int, freshness: str,
                  settings: Settings) -> list[dict]:
    """调用 Serper Google Search API，并转换为统一搜索结果结构。"""
    if not settings.serper_api_key.strip():
        raise ValueError("未配置 SERPER_API_KEY，无法使用 Serper 搜索")
    body = {"q": query, "num": limit}
    freshness_map = {"oneDay": "qdr:d", "oneWeek": "qdr:w", "oneMonth": "qdr:m", "oneYear": "qdr:y"}
    if freshness in freshness_map:
        body["tbs"] = freshness_map[freshness]
    payload = _post_search_json(
        "https://google.serper.dev/search", body,
        {"X-API-KEY": settings.serper_api_key.strip(), "User-Agent": "career-copilot/1.0"},
        settings, "Serper",
    )
    items = payload.get("organic")
    if not isinstance(items, list):
        detail = clean_text(payload.get("message") or payload.get("error"))
        raise ValueError(f"Serper 接口响应缺少 organic 列表{('：' + detail) if detail else ''}")
    results = _normalize_search_items(items, "serper", query, category, url_key="link")
    if not results:
        raise ValueError("Serper 接口没有返回包含标题和完整 URL 的网页结果")
    return results
