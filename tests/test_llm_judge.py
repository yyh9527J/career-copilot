from __future__ import annotations

import pytest

from eval.llm_judge import judge_resume, parse_judge_response, spearman
from tests.fakes import FakeLLM


def test_parse_judge_response_clamps_and_averages():
    result = parse_judge_response('{"relevance": 5, "factuality": 4, "specificity": 3, "readability": 9, "reason": "ok"}')
    assert result["readability"] == 5
    assert result["average"] == 4.25


def test_judge_resume_uses_llm():
    llm = FakeLLM(['{"relevance": 4, "factuality": 5, "specificity": 4, "readability": 4, "reason": "具体"}'])
    result = judge_resume(llm, {"title": "AI 应用", "skills": ["Python"]}, {"summary": "做过 RAG"})
    assert result["average"] == 4.25
    assert "AI 应用" in llm.calls[0]


def test_parse_judge_response_rejects_missing_json():
    with pytest.raises(ValueError):
        parse_judge_response("没有 JSON")


def test_spearman_perfect_and_reverse():
    assert spearman([1, 2, 3], [1, 2, 3]) == 1.0
    assert spearman([1, 2, 3], [3, 2, 1]) == -1.0
