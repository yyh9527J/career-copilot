"""LangChain 工具：把搜索、JD 抓取、项目检索、审计、生成暴露给模型。

工具都是闭包，绑定当前会话的 service / 素材，避免把用户数据放进全局状态。
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import StructuredTool

from career_copilot.jd import fetch_jd_text
from career_copilot.resume_quality import audit_resume
from career_copilot.retrieval import rank_project_profiles


def build_tools(
    service: Any,
    profile_text: str = "",
    project_profiles: list[dict] | None = None,
    jd: dict | None = None,
) -> list[StructuredTool]:
    """构造 5 个工具；模型可按需调用，不调用也不影响原有流水线。"""

    def search_jobs(query: str, limit: int = 5) -> list[dict]:
        """按关键词搜索岗位，返回标题、公司、链接和匹配分。"""
        rows = service.search_only(
            {"description": query, "limit": max(1, min(20, int(limit)))},
            profile_text,
        )
        return [
            {
                "title": row.get("title", ""),
                "company": row.get("company", ""),
                "url": row.get("url", ""),
                "match_score": (match or {}).get("score", 0),
            }
            for row, match in zip(rows, service.last_matches)
        ]

    def fetch_jd(url: str) -> str:
        """抓取岗位正文；失败时返回空字符串。"""
        try:
            return fetch_jd_text(url, service.settings)[:8000]
        except Exception:  # noqa: BLE001 - 工具失败由模型决定下一步
            return ""

    def retrieve_projects(query: str, limit: int = 4) -> list[dict]:
        """从用户项目素材中检索与当前 JD 最相关的项目。"""
        target = {"skills": [part for part in query.split() if part]}
        ranked = rank_project_profiles(
            project_profiles or service.last_projects or [],
            target,
            top_k=max(1, min(8, int(limit))),
        )
        return [
            {
                "name": item.get("name", ""),
                "tech_stack": item.get("tech_stack", []),
                "one_liner": item.get("one_liner", ""),
            }
            for item in ranked
        ]

    def audit_current_resume() -> dict:
        """审计当前生成结果，返回质量分、证据分和警告。"""
        packages = service.last_resumes or []
        if not packages:
            return {"error": "还没有生成简历"}
        result = audit_resume(
            packages[0].get("resume") or {},
            jd or {},
            profile_text=profile_text,
            project_profiles=project_profiles or service.last_projects,
        )
        return {
            "score": result.get("score", 0),
            "evidence_score": (result.get("evidence") or {}).get("score", 0),
            "warnings": result.get("warnings", [])[:5],
        }

    def generate_resume_tool(force: bool = False, extra_notes: str = "") -> dict:
        """为当前选中的岗位生成一份定向简历；force=True 时跳过适配门禁。"""
        rows = list(getattr(service, "last_results", []) or [])
        indexes = list(range(1, len(rows) + 1))
        packages = service.generate_resumes(
            profile_text,
            indexes=indexes,
            mode="targeted",
            force=force,
            extra_notes=extra_notes,
        )
        return {
            "count": len(packages),
            "title": (packages[0].get("jd") or {}).get("title", "") if packages else "",
            "quality": ((packages[0].get("resume") or {}).get("quality") or {}).get("score", 0)
            if packages else 0,
        }

    return [
        StructuredTool.from_function(search_jobs, name="search_jobs",
                                     description=search_jobs.__doc__ or ""),
        StructuredTool.from_function(fetch_jd, name="fetch_jd",
                                     description=fetch_jd.__doc__ or ""),
        StructuredTool.from_function(retrieve_projects, name="retrieve_projects",
                                     description=retrieve_projects.__doc__ or ""),
        StructuredTool.from_function(audit_current_resume, name="audit_resume",
                                     description=audit_current_resume.__doc__ or ""),
        StructuredTool.from_function(generate_resume_tool, name="generate_resume",
                                     description=generate_resume_tool.__doc__ or ""),
    ]


def tool_names(tools: list[StructuredTool]) -> list[str]:
    return [tool.name for tool in tools]


__all__ = ["build_tools", "tool_names"]
