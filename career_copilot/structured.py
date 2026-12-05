"""结构化输出：用 Pydantic 约束模型返回，失败时做一次修复重试。

模型偶尔会返回 markdown 代码块、缺字段或类型错误。这里统一走
`with_structured_output`，失败后把错误反馈给模型再试一次；仍失败
则返回 None，由调用方降级到规则解析，避免整条链路崩掉。
"""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel, Field, ValidationError

T = TypeVar("T", bound=BaseModel)


class JobDescription(BaseModel):
    """JD 结构化画像。"""

    title: str = ""
    company: str = ""
    city: str = ""
    salary: str = ""
    experience: str = ""
    education: str = ""
    responsibilities: list[str] = Field(default_factory=list, max_length=8)
    requirements: list[str] = Field(default_factory=list, max_length=12)
    skills: list[str] = Field(default_factory=list, max_length=15)
    highlights: list[str] = Field(default_factory=list, max_length=8)


class MatchAssessment(BaseModel):
    """岗位匹配结论，供 fit gate 与解释使用。"""

    score: int = Field(ge=0, le=100)
    verdict: str = ""
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class EvidenceClaim(BaseModel):
    claim: str
    status: str = "weak"
    source: str = ""


def invoke_structured(
    llm: Any,
    schema: type[T],
    messages: list[Any],
    *,
    retries: int = 1,
) -> T | None:
    """调用模型并校验 schema；失败时追加错误提示重试。"""
    if llm is None:
        return None
    structured = getattr(llm, "with_structured_output", None)
    if structured is None:
        return None
    try:
        runnable = structured(schema)
    except Exception:  # noqa: BLE001 - 某些模型不支持结构化输出
        return None

    current = list(messages)
    last_error = ""
    for _ in range(max(0, retries) + 1):
        try:
            result = runnable.invoke(current)
            if isinstance(result, schema):
                return result
            if isinstance(result, dict):
                return schema.model_validate(result)
        except (ValidationError, ValueError, TypeError) as exc:
            last_error = str(exc)[:500]
        except Exception:  # noqa: BLE001 - 网络/模型错误不在这里重试
            return None
        if last_error:
            current = list(messages) + [
                type(messages[-1])(
                    content=(
                        "上一次输出未通过 schema 校验，请只返回合法 JSON。"
                        f"\n错误：{last_error}"
                    )
                )
            ]
    return None


def parse_structured_jd(text: str, llm: Any) -> dict | None:
    """让模型直接产出 JobDescription；失败返回 None。"""
    from langchain_core.messages import HumanMessage

    prompt = (
        "把下面的招聘 JD 抽成结构化字段。不要编造原文没有的信息；"
        "skills 只保留硬技能；responsibilities 与 requirements 分开。\n\n"
        f"{text}"
    )
    model = invoke_structured(llm, JobDescription, [HumanMessage(content=prompt)])
    if model is None:
        return None
    return model.model_dump()
