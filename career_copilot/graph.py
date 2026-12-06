"""LangGraph 编排：关键词确认 -> 搜索 -> JD -> 匹配 -> 简历 -> 导出。

关键词确认发生在流水线之外（Web / CLI 的两阶段交互）：
若调用方传入 confirmed_request，understand 节点直接采用该参数，
不再调用模型重新解读，确保「搜什么」完全由用户确认的关键词决定。
其余节点都是同步纯编排，耗时操作在 CareerService。
"""

from __future__ import annotations

from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from career_copilot.clarify import profile_fields_to_text
from career_copilot.config import Settings, load_settings
from career_copilot.intent import parse_user_request
from career_copilot.llm import build_llm
from career_copilot.service import CareerService
from career_copilot.tools import build_tools

_UNSET = object()
MAX_REPAIR_ATTEMPTS = 2
AUDIT_SCORE_FLOOR = 80
EVIDENCE_SCORE_FLOOR = 60


class State(TypedDict, total=False):
    user_input: str
    profile_text: str
    profile_fields: dict
    project_urls: list[str]
    template_path: str
    template_id: str
    answers: dict
    request: dict
    confirmed_request: dict
    projects: list[dict]
    template: dict | None
    questions: list[dict]
    jobs: list[dict]
    jds: list[dict]
    matches: list[dict]
    packages: list[dict]
    files: list[dict]
    confirmed_highlights: list[dict]
    proposed_highlights: list[dict]
    attribution: dict
    mode: str
    stage: str
    error: str
    warnings: list[str]
    enforce_fit: bool
    force: bool
    fit_blocked: bool
    quality_audit: dict
    needs_repair: bool
    repair_attempts: int
    repair_history: list[str]
    messages: Annotated[list, "append"]


def create_session() -> dict:
    return {"messages": [], "stage": "idle"}


def build_graph(settings: Settings | None = None, service: CareerService | None = None,
                llm=_UNSET, checkpointer=None, interrupt_before=None):
    """构造并编译流水线图；显式传 llm=None 可强制使用离线规则路径。"""
    settings = settings or load_settings()
    service = service or CareerService(settings)
    llm = _try_build_llm(settings) if llm is _UNSET else llm
    service.llm = llm

    def understand(state: State) -> dict:
        confirmed = state.get("confirmed_request") or {}
        if confirmed.get("query"):
            # 用户已确认关键词，禁止模型重新改写搜索词
            return {"request": dict(confirmed), "stage": "keywords_confirmed"}
        request = parse_user_request(state["user_input"], llm, settings)
        return {"request": request, "stage": "understood"}

    def read_projects(state: State) -> dict:
        projects = service.analyze_projects(state.get("project_urls") or [])
        return {"projects": projects, "stage": "projects_parsed"}

    def read_template(state: State) -> dict:
        template = service.load_template(
            state.get("template_path"), state.get("template_id") or ""
        )
        return {"template": template, "stage": "template_parsed"}

    def search(state: State) -> dict:
        jobs, mode = service.search(state["request"])
        return {"jobs": jobs, "mode": mode, "stage": "searched"}

    def parse_jds(state: State) -> dict:
        jds = service.analyze_jds()
        return {"jds": jds, "stage": "jd_parsed"}

    def check_fit(state: State) -> dict:
        """可选适配门禁：全部岗位都 blocked 时提前结束，不浪费生成额度。"""
        if not state.get("enforce_fit") or state.get("force"):
            return {"fit_blocked": False, "stage": "fit_checked"}
        matches = service.last_matches or []
        if not matches:
            return {"fit_blocked": False, "stage": "fit_checked"}
        gates = [item.get("fit") or {} for item in matches]
        if gates and all(not gate.get("can_generate", True) for gate in gates):
            labels = [gate.get("label", "") for gate in gates]
            return {
                "fit_blocked": True,
                "stage": "fit_blocked",
                "error": f"当前岗位均不建议投（{', '.join(labels)}），请换关键词或放宽条件。",
            }
        return {"fit_blocked": False, "stage": "fit_checked"}

    def blocked(state: State) -> dict:
        return {
            "stage": "blocked",
            "packages": [],
            "files": [],
            "warnings": list(dict.fromkeys(service.last_warnings + [state.get("error", "")])),
        }

    def match_and_write(state: State) -> dict:
        service.last_answers = state.get("answers") or {}
        profile_fields = state.get("profile_fields") or {}
        structured_text = profile_fields_to_text(profile_fields)
        base_profile = state.get("profile_text") or ""
        # 结构化字段优先作为简历素材主体；旧的自由文本作为补充
        if structured_text:
            profile_text = (
                structured_text + "\n\n" + base_profile.strip()
                if base_profile.strip() else structured_text
            )
        else:
            profile_text = base_profile
        service.last_name = str(profile_fields.get("name") or "").strip()
        service.last_contact = {
            key: str(profile_fields.get(key) or "").strip()
            for key in ("phone", "email", "wechat", "homepage")
            if str(profile_fields.get(key) or "").strip()
        }
        packages = service.build_resumes(
            profile_text,
            confirmed_highlights=state.get("confirmed_highlights"),
            profile_fields=profile_fields,
            attribution=state.get("attribution"),
        )
        questions = service.prepare_questions(
            profile_text,
            job=(state.get("jds") or [{}])[0],
            answers=service.last_answers,
            profile_fields=profile_fields,
            attribution=state.get("attribution"),
        )
        return {
            "packages": packages,
            "matches": service.last_matches,
            "questions": questions,
            "proposed_highlights": service.last_proposed_highlights,
            "warnings": list(dict.fromkeys(service.last_warnings)),
            "stage": "resume_ready",
        }

    def _state_tools(state: State) -> dict:
        jd = (state.get("jds") or [{}])[0]
        return {
            tool.name: tool
            for tool in build_tools(
                service,
                profile_text=state.get("profile_text") or "",
                project_profiles=getattr(service, "last_projects", []) or [],
                jd=jd,
            )
        }

    def audit_quality(state: State) -> dict:
        """审计生成结果；分数或证据不足时进入有界修复循环。"""
        packages = list(state.get("packages") or [])
        if not packages:
            return {
                "quality_audit": {},
                "needs_repair": False,
                "stage": "audited",
            }
        try:
            report = _state_tools(state)["audit_resume"].invoke({})
        except Exception as exc:  # noqa: BLE001 - 审计失败不应中断已生成结果
            return {
                "quality_audit": {"error": str(exc)},
                "needs_repair": False,
                "stage": "audit_failed",
                "warnings": list(dict.fromkeys(
                    list(state.get("warnings") or []) + [f"简历审计失败：{exc}"]
                )),
            }
        if report.get("error"):
            return {
                "quality_audit": {"error": report["error"]},
                "needs_repair": False,
                "stage": "audited",
            }
        score = int(report.get("score") or 0)
        evidence_score = int(report.get("evidence_score") or 0)
        warnings = [str(item) for item in (report.get("warnings") or [])][:6]
        needs_repair = score < AUDIT_SCORE_FLOOR or (
            0 < evidence_score < EVIDENCE_SCORE_FLOOR
        )
        return {
            "quality_audit": {
                "score": score,
                "evidence_score": evidence_score,
                "warnings": warnings,
            },
            "needs_repair": needs_repair,
            "stage": "audited",
        }

    def repair_quality(state: State) -> dict:
        """把审计警告交回生成工具，最多修复 MAX_REPAIR_ATTEMPTS 轮。"""
        attempt = int(state.get("repair_attempts") or 0) + 1
        audit = state.get("quality_audit") or {}
        notes = "；".join(str(item) for item in (audit.get("warnings") or []))[:1500]
        try:
            _state_tools(state)["generate_resume"].invoke({
                "force": True,
                "extra_notes": notes,
            })
        except Exception as exc:  # noqa: BLE001 - 修复失败保留原稿并继续导出
            return {
                "repair_attempts": attempt,
                "needs_repair": False,
                "stage": "repair_failed",
                "warnings": list(dict.fromkeys(
                    list(state.get("warnings") or []) + [f"简历修复失败：{exc}"]
                )),
            }
        return {
            "packages": list(getattr(service, "last_resumes", []) or []),
            "matches": getattr(service, "last_matches", state.get("matches") or []),
            "repair_attempts": attempt,
            "repair_history": list(state.get("repair_history") or []) + [notes],
            "stage": "repaired",
        }

    def export_files(state: State) -> dict:
        result = service.export_all()
        return {"files": [{"name": name} for name in result.values()], "stage": "done"}

    graph = StateGraph(State)
    graph.add_node("understand", understand)
    graph.add_node("read_projects", read_projects)
    graph.add_node("read_template", read_template)
    graph.add_node("search", search)
    graph.add_node("parse_jds", parse_jds)
    graph.add_node("check_fit", check_fit)
    graph.add_node("blocked", blocked)
    graph.add_node("match_and_write", match_and_write)
    graph.add_node("audit", audit_quality)
    graph.add_node("repair", repair_quality)
    graph.add_node("export_files", export_files)
    graph.add_edge(START, "understand")
    graph.add_edge("understand", "read_projects")
    graph.add_edge("read_projects", "read_template")
    graph.add_edge("read_template", "search")
    graph.add_edge("search", "parse_jds")
    graph.add_edge("parse_jds", "check_fit")
    graph.add_conditional_edges(
        "check_fit",
        lambda state: "blocked" if state.get("fit_blocked") else "match_and_write",
        {"blocked": "blocked", "match_and_write": "match_and_write"},
    )
    graph.add_edge("blocked", END)
    graph.add_edge("match_and_write", "audit")
    graph.add_conditional_edges(
        "audit",
        lambda state: (
            "repair"
            if state.get("needs_repair")
            and int(state.get("repair_attempts") or 0) < MAX_REPAIR_ATTEMPTS
            else "export_files"
        ),
        {"repair": "repair", "export_files": "export_files"},
    )
    graph.add_edge("repair", "audit")
    graph.add_edge("export_files", END)
    return graph.compile(
        checkpointer=checkpointer,
        interrupt_before=list(interrupt_before or []),
    )


def _try_build_llm(settings: Settings):
    """无 key 时返回 None，让意图解析和 JD 解析走规则兜底。"""
    try:
        return build_llm(settings)
    except ValueError:
        return None


def run_pipeline(graph, user_input: str, profile_text: str,
                 recursion_limit: int = 25,
                 project_urls: list[str] | None = None,
                 template_path: str = "", answers: dict | None = None,
                 confirmed_request: dict | None = None,
                 profile_fields: dict | None = None,
                 confirmed_highlights: list[dict] | None = None,
                 attribution: dict | None = None,
                 template_id: str = "",
                 enforce_fit: bool = False,
                 force: bool = False) -> dict:
    """运行一次完整流水线，返回最终状态。

    confirmed_request 非空时代表用户已确认关键词，会被 understand 节点直接采用。
    profile_fields 非空时代表用户用了结构化表单，会被序列化为简历素材主体，
    并用于精确缺字段判断（取代关键词包含判断）。
    confirmed_highlights 为用户已确认的 AI 亮点建议，注入简历生成；
    attribution 为用户在弹窗中确认的归属与描述，作为可信素材注入；
    返回状态里的 proposed_highlights 是 AI 新一轮挖掘的建议，供前端展示。
    """
    result = graph.invoke(
        {
            "user_input": user_input,
            "profile_text": profile_text,
            "profile_fields": profile_fields or {},
            "project_urls": project_urls or [],
            "template_path": template_path,
            "template_id": template_id,
            "answers": answers or {},
            "confirmed_request": confirmed_request or {},
            "confirmed_highlights": confirmed_highlights or [],
            "attribution": attribution or {},
            "enforce_fit": enforce_fit,
            "force": force,
            "messages": [],
        },
        config={"recursion_limit": recursion_limit},
    )
    return dict(result)


__all__ = ["State", "build_graph", "create_session", "run_pipeline"]
