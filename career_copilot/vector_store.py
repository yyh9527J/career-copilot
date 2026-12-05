"""轻量向量存储：把项目/经历切成带元数据的 chunk，供混合检索引用。

默认是内存实现，可 save/load JSON；没有引入 Chroma/FAISS，是为了让离线评测
不依赖原生库。接口保持最小：add_texts / search / save / load。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from career_copilot.embeddings import HashEmbedder


class VectorStore:
    def __init__(self, embedder=None):
        self.embedder = embedder or HashEmbedder()
        self.texts: list[str] = []
        self.metadata: list[dict[str, Any]] = []
        self.matrix: np.ndarray | None = None

    def add_texts(self, texts: list[str], metadata: list[dict[str, Any]] | None = None) -> None:
        values = [str(item).strip() for item in texts if str(item).strip()]
        if not values:
            return
        vectors = self.embedder.encode(values)
        self.matrix = vectors if self.matrix is None else np.vstack([self.matrix, vectors])
        self.texts.extend(values)
        metas = list(metadata or [])
        self.metadata.extend(metas[:len(values)])
        self.metadata.extend({} for _ in range(max(0, len(values) - len(metas))))

    def search(self, query: str, top_k: int = 8) -> list[dict[str, Any]]:
        if self.matrix is None or not self.texts:
            return []
        q = self.embedder.encode([query])[0]
        scores = self.matrix @ q
        order = np.argsort(-scores)[:max(1, top_k)]
        return [
            {"text": self.texts[index], "score": float(scores[index]), **self.metadata[index]}
            for index in order
        ]

    def save(self, path: str | Path) -> None:
        data = {
            "texts": self.texts,
            "metadata": self.metadata,
            "vectors": self.matrix.tolist() if self.matrix is not None else [],
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path, embedder=None) -> "VectorStore":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        store = cls(embedder)
        store.texts = [str(item) for item in data.get("texts") or []]
        store.metadata = [dict(item) for item in data.get("metadata") or []]
        vectors = data.get("vectors") or []
        store.matrix = np.asarray(vectors, dtype=np.float32) if vectors else None
        return store


__all__ = ["VectorStore"]
