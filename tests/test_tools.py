"""结构化输出与工具注册测试。"""

from __future__ import annotations

from langchain_core.messages import HumanMessage

from career_copilot.structured import JobDescription, invoke_structured
from career_copilot.tools import build_tools, tool_names


class _StructuredFake:
    def __init__(self):
        self.calls = 0

    def with_structured_output(self, schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        return JobDescription(
            title="AI 应用开发实习生",
            skills=["Python", "LangGraph"],
            responsibilities=["开发 Agent 工作流"],
        )


def test_invoke_structured_returns_model():
    llm = _StructuredFake()
    result = invoke_structured(llm, JobDescription, [HumanMessage(content="jd")])
    assert result is not None
    assert result.title == "AI 应用开发实习生"
    assert "Python" in result.skills


def test_invoke_structured_without_capability_returns_none():
    class Plain:
        def invoke(self, messages):
            return "not structured"

    assert invoke_structured(Plain(), JobDescription, [HumanMessage(content="jd")]) is None


def test_invoke_structured_retries_after_validation_error():
    from pydantic import ValidationError

    class RetryFake:
        def __init__(self):
            self.calls = 0

        def with_structured_output(self, schema):
            return self

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                raise ValidationError.from_exception_data(
                    "JobDescription", [{"type": "missing", "loc": ("title",), "input": {}}]
                )
            return JobDescription(title="重试成功", skills=["Python"])

    llm = RetryFake()
    result = invoke_structured(llm, JobDescription, [HumanMessage(content="jd")])
    assert result is not None
    assert result.title == "重试成功"
    assert llm.calls == 2


def test_build_tools_exposes_five_tools(settings):
    from career_copilot.service import CareerService

    settings.demo_mode = True
    service = CareerService(settings, llm=None)
    names = tool_names(build_tools(service, profile_text="Python 后端"))
    assert names == [
        "search_jobs", "fetch_jd", "retrieve_projects",
        "audit_resume", "generate_resume",
    ]


def test_audit_tool_without_resume_returns_hint(settings):
    from career_copilot.service import CareerService

    settings.demo_mode = True
    service = CareerService(settings, llm=None)
    tool = {item.name: item for item in build_tools(service)}["audit_resume"]
    result = tool.invoke({})
    assert "还没有生成简历" in result["error"]
