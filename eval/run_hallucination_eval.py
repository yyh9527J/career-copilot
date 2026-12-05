"""证据核验评测：逐条比较账本判定与 expected。

指标：accuracy、unsupported precision/recall、混淆矩阵。用例为合成回归集，
真实简历样本不入库；不要把它当真实世界准确率。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from career_copilot.evidence import build_evidence_ledger  # noqa: E402


def load_cases(path: str | Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate(cases: list[dict]) -> dict:
    confusion = {"supported": {}, "weak": {}, "unsupported": {}}
    correct = 0
    for case in cases:
        ledger = build_evidence_ledger(
            case.get("resume") or {}, profile_text=case.get("profile", "")
        )
        actual = ledger["claims"][0]["status"] if ledger["claims"] else "unsupported"
        expected = case.get("expected", "unsupported")
        confusion.setdefault(expected, {})[actual] = confusion.setdefault(expected, {}).get(actual, 0) + 1
        correct += actual == expected
    total = max(1, len(cases))
    tp = confusion.get("unsupported", {}).get("unsupported", 0)
    fp = confusion.get("supported", {}).get("unsupported", 0) + confusion.get("weak", {}).get("unsupported", 0)
    fn = sum(count for status, count in confusion.get("unsupported", {}).items() if status != "unsupported")
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "cases": len(cases),
        "accuracy": round(correct / total, 3),
        "unsupported_precision": round(precision, 3),
        "unsupported_recall": round(recall, 3),
        "confusion": confusion,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(ROOT / "eval" / "hallucination_cases.jsonl"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = evaluate(load_cases(args.cases))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
