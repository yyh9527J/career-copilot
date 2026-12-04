"""亮点挖掘单元测试：解析归一化、降级、分组文本。"""

from __future__ import annotations

import json

from career_copilot.highlights import (
    attribution_to_text,
    highlights_to_text,
    mine_highlights,
    normalize_highlights,
)
from tests.fakes import FakeLLM


def test_normalize_highlights_sorts_and_caps():
    raw = {
        "highlights": [
            {"text": "次要", "relevance": 0.3, "confidence": "medium"},
            {"text": "主要", "relevance": 0.95, "confidence": "high"},
            {"text": "  ", "relevance": 0.5},  # 空文本应被丢弃
            {"text": "需核实", "relevance": 0.6, "confidence": "low",
             "needs_verify": False},  # low 自动标 needs_verify
        ]
    }
    items = normalize_highlights(raw)
    assert [i["text"] for i in items] == ["主要", "需核实", "次要"]
    assert items[0]["confidence"] == "high"
    assert items[1]["needs_verify"] is True  # low 置信度强制需核实
    assert all(0.0 <= i["relevance"] <= 1.0 for i in items)


def test_normalize_highlights_truncates_to_twelve():
    raw = {"highlights": [{"text": f"h{i}", "relevance": i / 100} for i in range(20)]}
    assert len(normalize_highlights(raw)) == 12


def test_normalize_highlights_accepts_list_and_rejects_garbage():
    assert normalize_highlights([{"text": "a", "relevance": 0.5}])[0]["text"] == "a"
    assert normalize_highlights(None) == []
    assert normalize_highlights({"highlights": "not a list"}) == []
    assert normalize_highlights({"highlights": [42, "str", {"text": "ok"}]})[-1]["text"] == "ok"


def test_mine_highlights_with_fake_llm_parses_fenced_json():
    payload = json.dumps({
        "highlights": [
            {"scope": "项目：图书平台", "scope_index": 0,
             "text": "基于 Redis 缓存优化查询", "why": "命中 JD 高并发",
             "grounding": "项目技术栈含 Redis", "confidence": "medium",
             "relevance": 0.88},
        ]
    }, ensure_ascii=False)
    llm = FakeLLM(["```json\n" + payload + "\n```"])
    items = mine_highlights(
        projects=[{"name": "图书平台"}], jd={"title": "后端"},
        profile_text="我做了图书平台后端", answers={}, llm=llm,
    )
    assert len(items) == 1
    assert items[0]["scope"] == "项目：图书平台"
    assert items[0]["text"] == "基于 Redis 缓存优化查询"
    assert items[0]["relevance"] == 0.88


def test_mine_highlights_degrades_gracefully():
    # 无 LLM
    assert mine_highlights(projects=[{"name": "x"}], jd={},
                           profile_text="有项目", llm=None) == []
    # 无事实（无项目且无背景）
    assert mine_highlights(projects=[], jd={}, profile_text="",
                           llm=FakeLLM(["x"])) == []
    # 解析失败
    assert mine_highlights(projects=[{"name": "x"}], jd={},
                           profile_text="有项目", llm=FakeLLM(["不是 JSON"])) == []


def test_highlights_to_text_groups_by_scope():
    confirmed = [
        {"scope": "项目：A", "text": "做了接口"},
        {"scope": "项目：A", "text": "做了缓存"},
        {"scope": "经历：实习", "text": "参与开发"},
        {"text": "无 scope 的条目"},
        {},  # 空项跳过
    ]
    text = highlights_to_text(confirmed)
    assert "【用户确认的简历亮点" in text
    assert text.index("项目：A") < text.index("经历：实习")
    assert "做了接口" in text and "做了缓存" in text
    assert "无 scope 的条目" in text
    assert highlights_to_text([]) == ""


def test_normalize_keeps_template_fields():
    raw = {"highlights": [
        {"text": "参与接口联调", "relevance": 0.6, "confidence": "medium",
         "is_template": True, "possibility": "high", "placeholder_hint": "补充接口名",
         "project_index": 0, "exp_index": 2},
        {"text": "主导架构选型", "relevance": 0.2, "confidence": "medium",
         "is_template": True, "possibility": "bogus", "exp_index": 2},
        {"text": "正常亮点", "relevance": 0.9, "confidence": "high"},
    ]}
    items = normalize_highlights(raw)
    tpl = [i for i in items if i["is_template"]]
    assert len(tpl) == 2
    first = next(i for i in tpl if i["text"] == "参与接口联调")
    assert first["possibility"] == "high"
    assert first["placeholder_hint"] == "补充接口名"
    assert first["project_index"] == 0
    assert first["exp_index"] == 2
    # 非法 possibility 归一化为空串
    second = next(i for i in tpl if i["text"] == "主导架构选型")
    assert second["possibility"] == ""


def test_mine_highlights_includes_code_points_in_prompt():
    projects = [{
        "name": "图书平台", "source_kind": "local", "tech_stack": [], "features": [],
        "code_points": [{
            "summary": "实现图书检索接口", "files": ["SearchController.java"],
            "kind": "feature", "detail": "", "evidence": "",
        }],
    }]
    llm = FakeLLM([json.dumps({"highlights": [
        {"scope": "项目：图书平台", "text": "实现图书检索接口",
         "grounding": "依据：SearchController.java", "confidence": "medium",
         "needs_verify": True, "relevance": 0.8, "project_index": 0},
    ]}, ensure_ascii=False)])
    items = mine_highlights(projects=projects, jd={"title": "后端"},
                            profile_text="", answers={}, llm=llm)
    prompt = llm.calls[0][0].content
    assert "实现图书检索接口" in prompt
    assert "SearchController.java" in prompt
    assert items and items[0]["project_index"] == 0
    assert items[0]["needs_verify"] is True


def test_mine_highlights_produces_experience_templates():
    experiences = [{"company": "某科技", "role": "后端实习", "period": "2025", "description": ""}]
    llm = FakeLLM([json.dumps({"highlights": [
        {"scope": "经历：某科技 后端实习", "text": "参与接口联调", "confidence": "medium",
         "relevance": 0.6, "is_template": True, "possibility": "high", "exp_index": 0,
         "placeholder_hint": "请补充实际参与的接口"},
        {"scope": "经历：某科技 后端实习", "text": "主导架构选型", "confidence": "low",
         "relevance": 0.2, "is_template": True, "possibility": "low", "exp_index": 0},
    ]}, ensure_ascii=False)])
    items = mine_highlights(projects=[], jd={"title": "后端实习"}, profile_text="",
                            answers={}, llm=llm, experiences=experiences)
    prompt = llm.calls[0][0].content
    assert "未提供" in prompt  # 缺描述的经历被标记，触发模板挖掘
    tpls = [i for i in items if i["is_template"]]
    assert len(tpls) == 2
    assert {t["possibility"] for t in tpls} == {"high", "low"}
    assert all(t["exp_index"] == 0 for t in tpls)
    low = next(t for t in tpls if t["possibility"] == "low")
    assert low["needs_verify"] is True  # low 强制需核实，不能默认写入


def test_attribution_to_text_trusted_block():
    text = attribution_to_text({
        "projects": [{"project_index": 0, "name": "图书平台",
                       "all_mine": True, "description": "检索和缓存是我做的"}],
        "experiences": [{"exp_index": 0, "company": "某科技",
                         "selected": ["接口联调"], "description": "日均 5000 条"}],
    })
    assert "客户确认的归属与描述" in text
    assert "图书平台" in text and "全部为本人完成" in text
    assert "接口联调" in text and "日均 5000 条" in text
    assert attribution_to_text(None) == ""
    assert attribution_to_text({"projects": []}) == ""  # 无实质内容返回空


def test_mine_highlights_receives_attribution_in_prompt():
    llm = FakeLLM([json.dumps({"highlights": []})])
    mine_highlights(
        projects=[{"name": "X"}], jd={}, profile_text="p", answers={}, llm=llm,
        attribution={"projects": [{"name": "X", "all_mine": True, "description": "检索是我做的"}]},
    )
    prompt = llm.calls[0][0].content
    assert "客户确认的归属与描述" in prompt
    assert "检索是我做的" in prompt
