from __future__ import annotations

from pathlib import Path

from eval.run_hallucination_eval import evaluate, load_cases

CASES = Path(__file__).resolve().parents[1] / "eval" / "hallucination_cases.jsonl"


def test_hallucination_cases_are_50_and_balanced():
    cases = load_cases(CASES)
    assert len(cases) == 50
    assert {case["expected"] for case in cases} == {"supported", "weak", "unsupported"}


def test_evidence_eval_reports_confusion():
    result = evaluate(load_cases(CASES))
    assert result["cases"] == 50
    assert 0 <= result["accuracy"] <= 1
    assert set(result["confusion"]) == {"supported", "weak", "unsupported"}
