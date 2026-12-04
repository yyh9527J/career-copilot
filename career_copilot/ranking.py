"""搜索结果的相关性评分、过滤与重排。

博查 API 按自己的顺序返回结果，其中常混入简历模板站、文库/百科页等
与查询意图无关的页面。本模块在入库前做一次轻量质量控制：
- 基于查询词与标题/摘要的词项重叠计算相关性；
- 按场景过滤明显不合意图的页面（招聘场景里的模板站、文库站）；
- 按正规招聘站点白名单加权（BOSS直聘/智联/牛客/实习僧等），
  低质信息源降权，让可信来源优先出现在结果前面；
- 按总分、可信度与发布时间重排，而不是照搬 API 顺序。
纯函数实现，不依赖模型与网络。
"""

from __future__ import annotations

import re
from datetime import datetime

from career_copilot.trusted_sites import site_info
from career_copilot.utils import clean_text

# 招聘场景下明显不相关的页面特征
JOB_NOISE_PATTERNS = [
    r"简历模板", r"简历下载", r"范文", r"模板下载", r"word简历", r"ppt模板",
    r"排行榜", r"排行榜页", r"试题及答案", r"文库",
]

STOP_WORDS = {"的", "了", "和", "与", "在", "是", "有", "及", "对", "为", "个", "年", "月", "日", "the", "a", "an", "of", "for", "and"}


def _tokens(text: str) -> set[str]:
    text = clean_text(text).lower()
    chinese = re.findall(r"[\u4e00-\u9fa5]{2,4}", text)
    english = re.findall(r"[a-z0-9+#.]{2,}", text)
    return {item for item in chinese + english if item not in STOP_WORDS}


def relevance_score(row: dict, query: str) -> float:
    """计算 0-1 的相关性分数：标题命中权重高于摘要。"""
    query_tokens = _tokens(query)
    if not query_tokens:
        return 0.5
    title_tokens = _tokens(row.get("title", ""))
    body_tokens = _tokens(" ".join([row.get("snippet", ""), row.get("summary", "")]))
    if not title_tokens and not body_tokens:
        return 0.0
    title_hits = len(query_tokens & title_tokens) / len(query_tokens)
    body_hits = len(query_tokens & body_tokens) / len(query_tokens)
    score = 0.7 * title_hits + 0.3 * body_hits
    # 标题完全不含任何查询词时降权
    if not (query_tokens & title_tokens):
        score *= 0.5
    return round(min(1.0, score), 3)


def _published_timestamp(row: dict) -> float:
    value = row.get("published_at") or ""
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _is_noise(row: dict, category: str) -> bool:
    text = " ".join([row.get("title", ""), row.get("snippet", ""), row.get("site_name", "")])
    if category == "jobs":
        if any(re.search(pattern, text, re.IGNORECASE) for pattern in JOB_NOISE_PATTERNS):
            return True
        if row.get("site_tier") == "low_quality":
            return True
    return False


def _site_bonus(row: dict, category: str) -> float:
    """优先读 annotate_results 预计算的分级，缺失时按 URL 现算。"""
    if category != "jobs":
        return 0.0
    if "site_bonus" in row:
        return float(row["site_bonus"])
    return float(site_info(str(row.get("url") or ""),
                           str(row.get("site_name") or ""),
                           str(row.get("title") or ""))["site_bonus"])


def rank_results(
    rows: list[dict],
    query: str,
    category: str = "general",
    min_score: float = 0.08,
) -> tuple[list[dict], int]:
    """过滤低相关结果并重排，返回 (排序后结果, 过滤条数)。

    min_score 刻意设低，避免误杀——只在标题/摘要与查询完全无关时才丢弃。
    demo 数据源不做相关性过滤（它是流程验证用的合成数据），但仍会参与
    站点加权排序，便于直观看到「正规站点优先」的效果。
    """
    if not rows:
        return [], 0
    is_demo = rows[0].get("source") == "demo"
    effective_min = 0.0 if is_demo else min_score

    kept: list[dict] = []
    dropped = 0
    scored: list[tuple[float, bool, float, int, dict]] = []
    for index, row in enumerate(rows):
        if _is_noise(row, category):
            dropped += 1
            continue
        score = relevance_score(row, query) + _site_bonus(row, category)
        score = round(max(0.0, min(1.5, score)), 3)
        if score < effective_min:
            dropped += 1
            continue
        enriched = dict(row)
        enriched["relevance_score"] = score
        kept.append(enriched)
        scored.append((score, bool(row.get("is_trusted")), _published_timestamp(row), -index, enriched))

    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
    return [item[4] for item in scored], dropped


__all__ = ["rank_results", "relevance_score"]
