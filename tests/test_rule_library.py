"""包装规则库：加载、上下文推断、冲突消解、优先级与预算。"""

from __future__ import annotations

import json

from career_copilot.rule_library import (
    build_rule_context,
    load_rule_library,
    rules_to_text,
    select_rules,
)


def _write_rules(tmp_path, rules):
    directory = tmp_path / "rules"
    directory.mkdir()
    (directory / "library.jsonl").write_text(
        "\n".join(json.dumps(rule, ensure_ascii=False) for rule in rules),
        encoding="utf-8",
    )


def _rule(rule_id, text, layer="core", **overrides):
    rule = {
        "id": rule_id,
        "text": text,
        "layer": layer,
        "roles": ["*"],
        "stages": [],
        "industries": [],
        "jd_features": [],
        "languages": ["zh"],
        "priority": 80,
        "utility": 0.5,
        "support_sources": 0,
        "pin": False,
        "override_core": False,
        "conflicts_with": [],
        "refines": [],
        "status": "active",
    }
    rule.update(overrides)
    return rule


def test_default_library_loads_without_warnings():
    library = load_rule_library()

    assert len(library["rules"]) >= 30
    assert library["version"]
    assert not library["warnings"]
    assert len({rule["id"] for rule in library["rules"]}) == len(library["rules"])


def test_bad_json_line_is_skipped(tmp_path):
    directory = tmp_path / "rules"
    directory.mkdir()
    (directory / "library.jsonl").write_text(
        '{"id":"a","text":"规则A"}\nnot-json\n', encoding="utf-8",
    )

    library = load_rule_library(tmp_path)

    assert [rule["id"] for rule in library["rules"]] == ["a"]
    assert library["warnings"]


def test_context_inference_backend_and_features():
    jd = {
        "title": "Java 后端开发",
        "skills": ["Java", "Spring Boot"],
        "requirements": ["有性能优化经验，关注 QPS 与延迟"],
    }

    context = build_rule_context(jd, "2026 届应届生")

    assert context["role_family"] == "backend"
    assert context["stage"] == "campus"
    assert "quant_heavy" in context["jd_features"]


def test_stage_inferred_from_profile_fields():
    context = build_rule_context(
        {}, "", {"experience": [{"company": "某公司", "role": "后端工程师"}]},
    )

    assert context["stage"] == "experienced"


def test_scope_filters_unrelated_rules(tmp_path):
    _write_rules(tmp_path, [
        _rule("core_1", "通用规则"),
        _rule("fe_1", "前端规则", layer="role", roles=["frontend"]),
    ])
    library = load_rule_library(tmp_path)

    selected = select_rules(library, {"role_family": "backend", "language": "zh"})

    ids = [rule["id"] for rule in selected["rules"]]
    assert "core_1" in ids
    assert "fe_1" not in ids


def test_unknown_industry_and_stage_exclude_scoped_rules(tmp_path):
    _write_rules(tmp_path, [
        _rule("core_1", "通用规则"),
        _rule("foreign_1", "外企规则", layer="industry", industries=["foreign"]),
        _rule("campus_1", "校招规则", layer="stage", stages=["campus"]),
    ])
    library = load_rule_library(tmp_path)

    selected = select_rules(library, {"language": "zh", "industry": "", "stage": ""})

    ids = [rule["id"] for rule in selected["rules"]]
    assert ids == ["core_1"]


def test_refines_replaces_parent(tmp_path):
    _write_rules(tmp_path, [
        _rule("core_parent", "写自我评价", priority=90),
        _rule("core_child", "自我评价必须绑定事实", priority=80,
              refines=["core_parent"]),
    ])
    library = load_rule_library(tmp_path)

    selected = select_rules(library, {"language": "zh"})

    ids = [rule["id"] for rule in selected["rules"]]
    assert ids == ["core_child"]


def test_override_core_wins_conflict(tmp_path):
    _write_rules(tmp_path, [
        _rule("core_selfeval", "写自我评价", priority=90),
        _rule(
            "ind_foreign", "外企不写自我评价", layer="industry",
            industries=["foreign"], priority=80, override_core=True,
            conflicts_with=["core_selfeval"],
        ),
    ])
    library = load_rule_library(tmp_path)

    selected = select_rules(library, {"industry": "foreign", "language": "zh"})

    ids = [rule["id"] for rule in selected["rules"]]
    assert "ind_foreign" in ids
    assert "core_selfeval" not in ids
    assert any(item["reason"] == "override_core" for item in selected["dropped"])


def test_conflict_keeps_higher_score(tmp_path):
    _write_rules(tmp_path, [
        _rule(
            "role_a", "项目写 3-4 条", layer="role", roles=["backend"],
            priority=90, conflicts_with=["role_b"],
        ),
        _rule(
            "role_b", "项目只写 1-2 条", layer="role", roles=["backend"],
            priority=60, conflicts_with=["role_a"],
        ),
    ])
    library = load_rule_library(tmp_path)

    selected = select_rules(library, {"role_family": "backend", "language": "zh"})

    ids = [rule["id"] for rule in selected["rules"]]
    assert "role_a" in ids
    assert "role_b" not in ids
    assert any(item["reason"] == "conflict" for item in selected["dropped"])


def test_budget_drops_lowest_priority(tmp_path):
    _write_rules(tmp_path, [
        _rule("core_high", "高优先级规则" * 10, priority=95),
        _rule("core_low", "低优先级规则" * 10, priority=50),
    ])
    library = load_rule_library(tmp_path)

    selected = select_rules(
        library, {"language": "zh"},
        budgets={"core": 120, "role": 0, "stage": 0, "industry": 0, "jd_feature": 0},
    )

    ids = [rule["id"] for rule in selected["rules"]]
    assert ids == ["core_high"]
    assert any(item["reason"] == "budget" for item in selected["dropped"])


def test_rules_to_text_has_no_ids(tmp_path):
    _write_rules(tmp_path, [_rule("core_1", "通用规则")])
    library = load_rule_library(tmp_path)

    text = rules_to_text(select_rules(library, {"language": "zh"}))

    assert "- 通用规则" in text
    assert "core_1" not in text
