"""故障注入：工具失败、空检索、结构化超时都不能拖垮主流程。"""

from __future__ import annotations

from langchain_core.messages import HumanMessage

from career_copilot.structured import JobDescription, invoke_structured
from career_copilot.tools import build_tools


def test_fetch_jd_tool_returns_empty_on_failure(settings, monkeypatch):
    from career_copilot.service import CareerService

    settings.demo_mode = True
    service = CareerService(settings, llm=None)
    monkeypatch.setattr(
        "career_copilot.tools.fetch_jd_text",
        lambda *_a, **_k: (_ for _ in ()).throw(TimeoutError("timeout")),
    )
    tool = {item.name: item for item in build_tools(service)}["fetch_jd"]
    assert tool.invoke({"url": "https://example.com/job"}) == ""


def test_retrieve_projects_with_empty_material(settings):
    from career_copilot.service import CareerService

    settings.demo_mode = True
    service = CareerService(settings, llm=None)
    tool = {item.name: item for item in build_tools(service, project_profiles=[])}[
        "retrieve_projects"
    ]
    assert tool.invoke({"query": "Python", "limit": 3}) == []


def test_structured_output_timeout_returns_none():
    class TimeoutLLM:
        def with_structured_output(self, schema):
            return self

        def invoke(self, messages):
            raise TimeoutError("model timeout")

    assert invoke_structured(
        TimeoutLLM(), JobDescription, [HumanMessage(content="jd")]
    ) is None
