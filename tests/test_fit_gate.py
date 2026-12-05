"""适配门禁：结论必须可解释，且不能把低匹配岗位静默放行。"""

from career_copilot.fit_gate import FIT_LABELS, assess_fit, gate_allows


def _match(score=70, tech=70, missing=None, hard=False):
    return {
        "score": score,
        "tech_coverage": tech,
        "missing_skills": missing or [],
        "hard_blocked": hard,
        "dimensions": {"tech": tech, "experience": 80},
        "reasons": ["测试原因"],
    }


def test_high_score_is_good_and_allows_generation():
    gate = assess_fit(_match(80, 80), {"title": "后端", "requirements": ["熟悉 Python"]})
    assert gate["status"] == "good"
    assert gate["label"] == FIT_LABELS["good"]
    assert gate["can_generate"] is True
    assert gate["requirements"]
    assert gate["actions"]


def test_mid_score_is_stretch_not_blocked():
    gate = assess_fit(_match(48, 40, ["Java"]), {"title": "后端", "skills": ["Python"]})
    assert gate["status"] == "stretch"
    assert gate["can_generate"] is True
    assert any("Java" in item for item in gate["actions"])


def test_low_score_blocks_generation_and_explains_why():
    gate = assess_fit(_match(20, 10, ["Java", "Go"]),
                      {"title": "后端", "requirements": ["熟悉 Java"]})
    assert gate["status"] == "blocked"
    assert gate["can_generate"] is False
    allowed, reason = gate_allows(gate)
    assert allowed is False
    assert "不建议投" in reason
    assert "Java" in "".join(gate["actions"])


def test_hard_condition_blocks_even_with_high_score():
    gate = assess_fit(_match(90, 90, hard=True), {"title": "后端", "requirements": ["本科"]})
    assert gate["status"] == "blocked"
    assert gate["force_required"] is True


def test_force_overrides_gate_but_keeps_reason():
    gate = assess_fit(_match(20, 10), {"title": "后端", "requirements": ["熟悉 Java"]})
    allowed, reason = gate_allows(gate, force=True)
    assert allowed is True
    assert reason == ""
