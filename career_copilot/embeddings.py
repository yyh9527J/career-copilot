"""Embedding 适配层。

默认实现是**确定性哈希向量**，不依赖模型服务，保证离线、可复现、无 API key
也能跑通混合检索与评测。它只做词/字符片段的哈希投影，不具备真正的语义泛化
能力，因此文档和评测里必须明确标注为 `hash` baseline。

生产环境可设置 `EMBEDDING_API_KEY` 使用 OpenAI 兼容的 embeddings 接口；
未设置时退回 hash。这样“可运行”和“可升级”分开，不让评测依赖网络。
"""

from __future__ import annotations

import hashlib
import re
from typing import Iterable, Sequence

import numpy as np

DEFAULT_DIM = 256
_TOKEN = re.compile(r"[A-Za-z0-9_+#.]+|[\u4e00-\u9fff]")


def tokens(text: str) -> list[str]:
    """英文按词、中文按字，并补 2-gram，兼顾精确词和中文短语。"""
    raw = _TOKEN.findall(str(text or "").lower())
    grams = list(raw)
    for index in range(len(raw) - 1):
        grams.append(raw[index] + raw[index + 1])
    return grams


class HashEmbedder:
    """无依赖的 hashing trick 向量；用于离线 baseline，不宣称语义能力。"""

    name = "hash"

    def __init__(self, dim: int = DEFAULT_DIM):
        self.dim = max(32, int(dim))

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        matrix = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in tokens(text):
                bucket = int(hashlib.md5(token.encode("utf-8")).hexdigest(), 16) % self.dim
                sign = 1.0 if int(hashlib.md5(("s" + token).encode()).hexdigest(), 16) % 2 else -1.0
                matrix[row, bucket] += sign
            norm = float(np.linalg.norm(matrix[row]))
            if norm:
                matrix[row] /= norm
        return matrix


class OpenAIEmbedder:
    """OpenAI 兼容 embeddings；需要 `EMBEDDING_API_KEY` 和可选 base URL。"""

    name = "openai"

    def __init__(self, model: str, api_key: str, base_url: str = ""):
        from openai import OpenAI

        kwargs = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        self.client = OpenAI(**kwargs)
        self.model = model

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        response = self.client.embeddings.create(model=self.model, input=list(texts))
        rows = [item.embedding for item in sorted(response.data, key=lambda item: item.index)]
        matrix = np.asarray(rows, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return matrix / norms


def build_embedder(settings=None):
    """优先真实 embedding，没有 key 时返回 hash baseline。"""
    key = str(getattr(settings, "embedding_api_key", "") or "").strip()
    if key:
        return OpenAIEmbedder(
            model=str(getattr(settings, "embedding_model", "text-embedding-3-small")),
            api_key=key,
            base_url=str(getattr(settings, "embedding_base_url", "") or ""),
        )
    return HashEmbedder()


def cosine_scores(query: str, documents: Iterable[str], embedder=None) -> list[float]:
    embedder = embedder or HashEmbedder()
    docs = [str(item) for item in documents]
    if not docs:
        return []
    matrix = embedder.encode([str(query), *docs])
    return [float(value) for value in (matrix[1:] @ matrix[0])]


__all__ = [
    "HashEmbedder", "OpenAIEmbedder", "build_embedder", "cosine_scores", "tokens",
]
