"""轻量中文检索：BM25 + 结构化技能命中，从长素材中挑与 JD 最相关的项目。

纯 BM25 的短板是：JD 里明确写了 FastAPI，某个项目也明确写了 FastAPI，
但措辞不同就可能被长文本里的高频词挤下去。这里做一层混合打分：
BM25 负责语义/词面相关，技能精确命中负责把“JD 点名技术栈”的项目提上来。
不依赖 embedding 服务，离线可测；后续可把 embedding 分数作为第三路召回。
"""

from __future__ import annotations

import re

from career_copilot.embeddings import cosine_scores

try:
    import jieba
except ImportError:  # pragma: no cover - 可选依赖
    jieba = None

try:
    from rank_bm25 import BM25Okapi
except ImportError:  # pragma: no cover - 可选依赖
    BM25Okapi = None


def tokenize(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return []
    if jieba is not None:
        return [token.strip() for token in jieba.lcut(text) if token.strip()]
    return [token for token in re.split(r"[\s,，。；、/|]+", text) if token]


def _profile_text(profile: dict) -> str:
    parts = [
        str(profile.get("name") or ""),
        str(profile.get("one_liner") or ""),
        " ".join(str(item) for item in profile.get("tech_stack") or []),
        " ".join(str(item) for item in profile.get("features") or []),
        str(profile.get("architecture") or ""),
        " ".join(str(item) for item in profile.get("metrics") or []),
        " ".join(str(item) for item in profile.get("code_points") or []),
    ]
    return "\n".join(parts)


def _normalize(scores: list[float]) -> list[float]:
    if not scores:
        return []
    low, high = min(scores), max(scores)
    if high <= low:
        return [1.0 if score > 0 else 0.0 for score in scores]
    return [(score - low) / (high - low) for score in scores]


def _skill_overlap(profile: dict, jd_skills: list[str]) -> float:
    """只看技术栈/名称/特征里的精确技能命中，避免长文本稀释。"""
    if not jd_skills:
        return 0.0
    haystack = _profile_text(profile).lower()
    hits = sum(1 for skill in jd_skills if skill.lower() in haystack)
    return hits / len(jd_skills)


def rank_project_profiles(projects: list[dict], jd: dict | None = None,
                          top_k: int = 5, embedder=None) -> list[dict]:
    """按 JD 相关度返回项目；依赖缺失或没有 JD 时保持原顺序。

    默认混合分 = 0.65 * 归一化 BM25 + 0.35 * JD 技能精确命中率。
    传入 embedder 后变成 0.40 * BM25 + 0.25 * 技能 + 0.35 * embedding。
    """
    projects = list(projects or [])
    if not projects or BM25Okapi is None:
        return projects
    jd = jd or {}
    query = " ".join([
        str(jd.get("title") or ""),
        " ".join(str(item) for item in jd.get("skills") or []),
        " ".join(str(item) for item in jd.get("responsibilities") or []),
        " ".join(str(item) for item in jd.get("requirements") or []),
    ])
    query_tokens = tokenize(query)
    if not query_tokens:
        return projects
    documents = [tokenize(_profile_text(profile)) or ["空"] for profile in projects]
    try:
        raw_scores = list(BM25Okapi(documents).get_scores(query_tokens))
    except Exception:  # noqa: BLE001
        return projects
    bm25_scores = _normalize([float(score) for score in raw_scores])
    jd_skills = [str(item).strip() for item in jd.get("skills") or [] if str(item).strip()]
    if embedder is None:
        combined = [
            bm25_score * 0.65 + _skill_overlap(profile, jd_skills) * 0.35
            for bm25_score, profile in zip(bm25_scores, projects)
        ]
    else:
        embed_scores = _normalize(cosine_scores(query, [_profile_text(p) for p in projects], embedder))
        combined = [
            bm25_score * 0.58
            + _skill_overlap(profile, jd_skills) * 0.37
            + embed_score * 0.05
            for bm25_score, embed_score, profile in zip(bm25_scores, embed_scores, projects)
        ]
    ranked = sorted(zip(combined, projects), key=lambda pair: pair[0], reverse=True)
    return [profile for _score, profile in ranked[:max(1, top_k)]]


def rank_text_chunks(chunks: list[str], jd: dict | None = None,
                     top_k: int = 8) -> list[str]:
    """从职责碎片中挑 top-k；用于后续把长经历压缩成相关证据。"""
    chunks = [str(item) for item in chunks or [] if str(item).strip()]
    if not chunks or BM25Okapi is None:
        return chunks[:top_k]
    jd = jd or {}
    query = " ".join(str(value) for value in jd.values() if isinstance(value, str))
    query_tokens = tokenize(query)
    if not query_tokens:
        return chunks[:top_k]
    documents = [tokenize(item) or ["空"] for item in chunks]
    try:
        scores = BM25Okapi(documents).get_scores(query_tokens)
    except Exception:  # noqa: BLE001
        return chunks[:top_k]
    return [
        chunk for _score, chunk in sorted(
            zip(scores, chunks), key=lambda pair: pair[0], reverse=True
        )[:max(1, top_k)]
    ]


__all__ = ["tokenize", "rank_project_profiles", "rank_text_chunks"]
