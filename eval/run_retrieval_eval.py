"""检索评测：Recall@5 / MRR / nDCG@5。

`--mode bm25` 是当前生产默认（BM25 + 技能）；`--mode hybrid` 加哈希向量。
两个模式都使用同一个 top_k=5，便于消融。用例是合成的角色族回归集，
不是人工标注的真实招聘数据，结论只能用于“是否退化”，不能当招聘准确率。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from career_copilot.embeddings import HashEmbedder  # noqa: E402
from career_copilot.retrieval import rank_project_profiles  # noqa: E402


def load_cases(path: str | Path) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def evaluate(cases: list[dict], mode: str = "hybrid", top_k: int = 5) -> dict:
    embedder = HashEmbedder() if mode == "hybrid" else None
    hits, reciprocal, ndcg = 0.0, 0.0, 0.0
    per_family: dict[str, dict] = {}
    for case in cases:
        relevant = set(case.get("relevant") or [])
        ranked = rank_project_profiles(
            case.get("projects") or [], case.get("jd") or {}, top_k=top_k, embedder=embedder
        )
        ids = [str(project.get("id")) for project in ranked]
        found = relevant & set(ids)
        hits += len(found) / max(1, len(relevant))
        first = next((index for index, pid in enumerate(ids, 1) if pid in relevant), None)
        reciprocal += 1.0 / first if first else 0.0
        gains = sum(1.0 / math.log2(index + 1) for index, pid in enumerate(ids, 1) if pid in relevant)
        ideal = sum(1.0 / math.log2(index + 1) for index in range(1, min(len(relevant), top_k) + 1))
        ndcg += gains / ideal if ideal else 0.0
        family = case.get("family", "other")
        bucket = per_family.setdefault(family, {"n": 0, "recall": 0.0, "mrr": 0.0})
        bucket["n"] += 1
        bucket["recall"] += len(found) / max(1, len(relevant))
        bucket["mrr"] += 1.0 / first if first else 0.0
    total = max(1, len(cases))
    for bucket in per_family.values():
        bucket["recall"] = round(bucket["recall"] / bucket["n"], 3)
        bucket["mrr"] = round(bucket["mrr"] / bucket["n"], 3)
    return {
        "mode": mode,
        "cases": len(cases),
        "recall_at_5": round(hits / total, 3),
        "mrr": round(reciprocal / total, 3),
        "ndcg_at_5": round(ndcg / total, 3),
        "per_family": per_family,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="eval/retrieval_cases.jsonl")
    parser.add_argument("--mode", choices=["bm25", "hybrid"], default="hybrid")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    cases = load_cases(args.cases)
    if args.compare:
        results = [evaluate(cases, mode="bm25", top_k=args.top_k), evaluate(cases, mode="hybrid", top_k=args.top_k)]
    else:
        results = [evaluate(cases, mode=args.mode, top_k=args.top_k)]
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
