"""证据账本：能区分有素材依据的句子和凭空补的句子。"""

from career_copilot.evidence import build_evidence_ledger


def _resume():
    return {
        "summary": "Java 后端开发",
        "experience": [{
            "company": "某公司", "role": "后端实习",
            "responsibilities": ["使用 Java 和 Spring Boot 开发订单接口"],
            "outcomes": ["接口平均耗时降低 30%"],
        }],
        "projects": [],
        "skills": ["Java"],
    }


def test_grounded_content_is_supported():
    ledger = build_evidence_ledger(
        _resume(),
        profile_text="某公司后端实习，使用 Java 和 Spring Boot 开发订单接口。\n接口平均耗时降低 30%。",
    )
    assert ledger["counts"]["unsupported"] == 0
    assert ledger["score"] >= 80
    assert ledger["claims"][0]["sources"]


def test_fabricated_metric_is_unsupported():
    resume = _resume()
    resume["experience"][0]["outcomes"] = ["接口平均耗时降低 72%"]
    ledger = build_evidence_ledger(resume, profile_text="使用 Java 开发订单接口。")
    statuses = [claim["status"] for claim in ledger["claims"]]
    assert "unsupported" in statuses
    assert ledger["warnings"]
    assert any("72%" in issue for claim in ledger["claims"] for issue in claim["issues"])


def test_risky_wording_without_source_is_at_most_weak():
    resume = _resume()
    resume["experience"][0]["responsibilities"] = ["独立主导订单系统重构"]
    ledger = build_evidence_ledger(resume, profile_text="参与订单系统开发，使用 Java。")
    claim = ledger["claims"][0]
    assert claim["status"] != "supported"
    assert any("独立" in issue for issue in claim["issues"])


def test_empty_source_does_not_claim_support():
    ledger = build_evidence_ledger(_resume())
    assert ledger["counts"]["supported"] == 0
    assert ledger["counts"]["unsupported"] > 0
