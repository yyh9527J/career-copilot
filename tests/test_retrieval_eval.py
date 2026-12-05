from __future__ import annotations

import json
from pathlib import Path

from career_copilot.retrieval import rank_project_profiles
from eval.run_retrieval_eval import evaluate, load_cases

CASES = Path(__file__).resolve().parents[1] / "eval" / "retrieval_cases.jsonl"


def test_retrieval_cases_are_50_and_have_labels():
    cases = load_cases(CASES)
    assert len(cases) == 50
    assert all(case["relevant"] and len(case["projects"]) >= 10 for case in cases)


def test_hybrid_returns_ranked_subset():
    cases = load_cases(CASES)[:1]
    ranked = rank_project_profiles(
        cases[0]["projects"], cases[0]["jd"], top_k=5, embedder=__import__(
            "career_copilot.embeddings", fromlist=["HashEmbedder"]
        ).HashEmbedder()
    )
    assert len(ranked) == 5
    ids = [project["id"] for project in ranked]
    assert len(set(ids)) == 5


def test_retrieval_eval_reports_metrics():
    result = evaluate(load_cases(CASES), mode="bm25")
    assert result["cases"] == 50
    assert 0 <= result["recall_at_5"] <= 1
    assert 0 <= result["mrr"] <= 1
    assert 0 <= result["ndcg_at_5"] <= 1
    json.dumps(result)
