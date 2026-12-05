from __future__ import annotations

import numpy as np

from career_copilot.embeddings import HashEmbedder, cosine_scores
from career_copilot.vector_store import VectorStore


def test_hash_embedder_is_deterministic_and_normalized():
    embedder = HashEmbedder(dim=64)
    first = embedder.encode(["LangGraph 文档问答", "后端 FastAPI"])
    second = embedder.encode(["LangGraph 文档问答", "后端 FastAPI"])
    assert first.shape == (2, 64)
    assert np.allclose(first, second)
    assert np.allclose(np.linalg.norm(first, axis=1), 1.0)


def test_cosine_scores_prefers_overlap():
    scores = cosine_scores("FastAPI 订单服务", ["FastAPI 订单服务", "Vue 数据看板"])
    assert scores[0] > scores[1]


def test_vector_store_roundtrip(tmp_path):
    store = VectorStore()
    store.add_texts(["订单服务 FastAPI", "推荐系统 PyTorch"], [{"id": "a"}, {"id": "b"}])
    hits = store.search("FastAPI 订单", top_k=1)
    assert hits[0]["id"] == "a"
    path = tmp_path / "vectors.json"
    store.save(path)
    loaded = VectorStore.load(path)
    assert loaded.search("推荐 PyTorch", top_k=1)[0]["id"] == "b"
