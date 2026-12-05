"""轻量中文检索：用 jieba + BM25 从长素材中挑与 JD 最相关的项目。"""

from __future__ import annotations

import re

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


def rank_project_profiles(projects: list[dict], jd: dict | None = None,
                          top_k: int = 5) -> list[dict]:
    """按 JD 相关度返回项目；依赖缺失或没有 JD 时保持原顺序。"""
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
        scores = BM25Okapi(documents).get_scores(query_tokens)
    except Exception:  # noqa: BLE001
        return projects
    ranked = sorted(zip(scores, projects), key=lambda pair: pair[0], reverse=True)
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
