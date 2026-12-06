"""FastAPI Web 入口：会话隔离的一次性流水线 + 产物下载。"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from career_copilot.analytics import CLIENT_EVENTS, FunnelStore
from career_copilot.clarify import profile_fields_to_text
from career_copilot.config import (
    ENV_WRITABLE_KEYS,
    LLM_PROVIDERS,
    SEARCH_PROVIDERS,
    Settings,
    key_status,
    load_settings,
    update_env_file,
)
from career_copilot.graph import build_graph, run_pipeline
from career_copilot.intent import confirm_keywords, parse_user_request, prepare_keywords
from career_copilot.jd_import import import_jd
from career_copilot.llm import build_llm
from career_copilot.observability import TraceStore
from career_copilot.project import analyze_project, fetch_project
from career_copilot.service import CareerService
from career_copilot.storage import SearchRepository
from career_copilot.template import (
    builtin_template_asset,
    builtin_template_path,
    builtin_templates,
    parse_template,
)
from career_copilot.template_store import (
    delete_user_template,
    list_user_templates,
    register_user_template,
    resolve_user_template,
    resolve_user_template_preview,
    store_dir,
)
from career_copilot.trusted_sites import all_trusted_sites

STATIC_DIR = Path(__file__).resolve().parent / "static"
DOWNLOAD_NAMES = (
    "results.csv", "results.json", "report.md", "analysis.xlsx",
    "resume.md", "resume.json", "resume.docx", "resume.pdf",
)
MEDIA_TYPES = {
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}
SESSION_ID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_UNSET = object()


def _safe_file_part(value: str, fallback: str = "") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "-", str(value or "")).strip(" .-")
    return cleaned[:40] or fallback


def _download_name(runtime, filename: str) -> str:
    """简历下载用「姓名-岗位-简历.pdf」这类可直接投递的文件名。"""
    if filename not in ("resume.pdf", "resume.docx"):
        return filename
    name = _safe_file_part(getattr(runtime.service, "last_name", ""), "")
    job = ""
    jobs = getattr(runtime.service, "last_jds", None) or []
    if jobs:
        job = _safe_file_part(str(jobs[0].get("title") or ""), "")
    suffix = Path(filename).suffix
    return "-".join(part for part in (name, job, "简历") if part) + suffix


def _profile_text(profile: str, profile_fields: dict) -> str:
    """结构化字段优先作为简历素材主体，自由文本作为补充。"""
    structured = profile_fields_to_text(profile_fields)
    base = (profile or "").strip()
    if structured:
        return f"{structured}\n\n{base}" if base else structured
    return base


def _search_request(limit: int | None, freshness: str | None, role: str,
                    city: str, salary: str, availability: str) -> dict[str, Any]:
    base: dict[str, Any] = {}
    if limit is not None:
        base["limit"] = limit
    if freshness:
        base["freshness"] = freshness
    if city.strip():
        base["city"] = city.strip()
        base["filter_city"] = city.strip()
    if role.strip():
        base["filter_role"] = role.strip()
    if salary.strip():
        base["filter_salary"] = salary.strip()
    if availability.strip():
        base["filter_availability"] = availability.strip()
    return base


class KeywordsRequest(BaseModel):
    description: str = Field(..., min_length=2, max_length=4000)
    session_id: str | None = Field(default=None)


class KeywordsResponse(BaseModel):
    session_id: str
    source: str                      # direct：用户直接给关键词 / parsed：由描述解读
    keywords: str
    request: dict[str, Any]
    tokens: list[str]
    trusted_sites: list[dict[str, Any]]
    message: str


class RunRequest(BaseModel):
    description: str = Field(..., min_length=2, max_length=4000)
    # 自由文本背景与结构化字段二选一；结构化字段优先用于精确缺字段判断
    profile: str = Field(default="", max_length=20000)
    profile_fields: dict[str, Any] = Field(default_factory=dict)
    # 用户确认（可编辑）后的关键词；为空表示沿用自动解析，兼容一步到位的旧调用
    keywords: str = Field(default="")
    search_limit: int | None = Field(default=None)
    search_freshness: str | None = Field(default=None)
    # 求职意向筛选（用于搜索，不属于个人档案）
    filter_role: str = Field(default="", max_length=80)
    filter_city: str = Field(default="", max_length=40)
    filter_salary: str = Field(default="", max_length=40)
    filter_availability: str = Field(default="", max_length=40)
    project_urls: list[str] = Field(default_factory=list)
    template_path: str = Field(default="")
    template_id: str = Field(default="")
    answers: dict[str, str] = Field(default_factory=dict)
    # 用户已确认的 AI 亮点建议（勾选/编辑后）；注入简历生成
    highlights: list[dict] = Field(default_factory=list)
    # 用户在弹窗中确认的归属与描述（项目/实习），作为可信素材注入
    attribution: dict[str, Any] = Field(default_factory=dict)
    session_id: str | None = Field(default=None)


class SearchRequest(BaseModel):
    """搜索阶段：只召回岗位并给出匹配标签，不生成简历。"""

    description: str = Field(default="", max_length=4000)
    profile: str = Field(default="", max_length=20000)
    profile_fields: dict[str, Any] = Field(default_factory=dict)
    keywords: str = Field(default="")
    search_limit: int | None = Field(default=None)
    search_freshness: str | None = Field(default=None)
    filter_role: str = Field(default="", max_length=80)
    filter_city: str = Field(default="", max_length=40)
    filter_salary: str = Field(default="", max_length=40)
    filter_availability: str = Field(default="", max_length=40)
    project_urls: list[str] = Field(default_factory=list)
    answers: dict[str, str] = Field(default_factory=dict)
    highlights: list[dict] = Field(default_factory=list)
    attribution: dict[str, Any] = Field(default_factory=dict)
    hide_applied: bool = Field(default=False)
    hide_skipped: bool = Field(default=False)
    trusted_only: bool = Field(default=False)
    min_match_score: int = Field(default=0, ge=0, le=100)
    candidate_id: str = Field(default="default", max_length=80)
    session_id: str | None = Field(default=None)


class ResumeRequest(BaseModel):
    """生成阶段：只对用户选中的岗位生成定向简历或岗位族通用底稿。"""

    session_id: str
    profile: str = Field(default="", max_length=20000)
    profile_fields: dict[str, Any] = Field(default_factory=dict)
    answers: dict[str, str] = Field(default_factory=dict)
    highlights: list[dict] = Field(default_factory=list)
    attribution: dict[str, Any] = Field(default_factory=dict)
    project_urls: list[str] = Field(default_factory=list)
    template_path: str = Field(default="")
    template_id: str = Field(default="")
    extra_notes: str = Field(default="", max_length=4000)
    zero_experience: dict[str, str] = Field(default_factory=dict)
    mode: str = Field(default="targeted")     # targeted：定向简历 / base：岗位族底稿
    indexes: list[int] = Field(default_factory=list)   # 岗位卡片序号（从 1 开始）
    urls: list[str] = Field(default_factory=list)
    # 手动导入的 JD id；与 indexes/urls 可同时使用
    jd_ids: list[int] = Field(default_factory=list)
    # 适配门禁：不建议投的岗位默认拒绝生成；用户明确确认后可强制覆盖
    force: bool = Field(default=False)


class JdImportRequest(BaseModel):
    """手动导入 JD：粘贴招聘软件中的岗位正文。"""

    text: str = Field(..., min_length=20, max_length=12000)
    title: str = Field(default="", max_length=80)
    company: str = Field(default="", max_length=80)


class PrepareRequest(BaseModel):
    """生成前准备：为缺描述的实习列候选工作项，并带回项目归属素材。"""

    session_id: str
    profile_fields: dict[str, Any] = Field(default_factory=dict)
    indexes: list[int] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)


class FeedbackRequest(BaseModel):
    """岗位反馈：已投递 / 不感兴趣 / 已准备；status 为空表示撤销。"""

    external_id: str = Field(..., min_length=1)
    status: str = Field(default="")
    url: str = Field(default="")
    title: str = Field(default="")
    company: str = Field(default="")
    note: str = Field(default="")
    candidate_id: str = Field(default="default", max_length=80)


class ClientEvent(BaseModel):
    """前端漏斗事件：只收动作和少量上下文，不收简历正文/姓名/手机号。"""

    event: str = Field(..., min_length=1, max_length=40)
    session_id: str = Field(default="", max_length=80)
    meta: dict[str, Any] = Field(default_factory=dict)


class RunResponse(BaseModel):
    session_id: str
    query: str
    keywords: str = ""
    mode: str
    stage: str
    jobs: list[dict[str, Any]]
    job_cards: list[dict[str, Any]] = Field(default_factory=list)
    matches: list[dict[str, Any]]
    resumes: list[dict[str, Any]]
    files: list[dict[str, Any]]
    projects: list[dict[str, Any]] = Field(default_factory=list)
    template: dict[str, Any] | None = Field(default=None)
    questions: list[dict[str, Any]] = Field(default_factory=list)
    # AI 挖掘的亮点建议（未确认），供前端展示给用户勾选/编辑
    proposed_highlights: list[dict[str, Any]] = Field(default_factory=list)
    query_variants: list[str] = Field(default_factory=list)
    trusted_count: int = 0
    requested_limit: int = 0
    returned_count: int = 0
    fallback_links: list[dict[str, Any]] = Field(default_factory=list)
    trusted_sites: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: int
    warnings: list[str] = Field(default_factory=list)
    error: str = ""


@dataclass
class SessionRuntime:
    session_id: str
    service: CareerService
    graph: Any
    state: dict
    output_dir: Path
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_access: float = field(default_factory=time.monotonic)

    def touch(self) -> None:
        self.last_access = time.monotonic()


class SessionManager:
    """会话隔离 + 空闲 TTL 清理。

    每次 get / get_or_create 会刷新 last_access，并顺带清理过期会话与磁盘目录。
    """

    def __init__(self, settings: Settings, llm=None):
        self.settings = settings
        self._llm = llm
        self._sessions: dict[str, SessionRuntime] = {}
        self._lock = threading.Lock()

    @property
    def ttl_seconds(self) -> int:
        return max(60, int(getattr(self.settings, "session_ttl_seconds", 3600) or 3600))

    @staticmethod
    def valid_session_id(session_id: str) -> bool:
        return bool(SESSION_ID_PATTERN.fullmatch(session_id))

    def _create(self, session_id: str) -> SessionRuntime:
        output_dir = self.settings.output_path(
            f"exports/sessions/{session_id}"
        )
        service = CareerService(
            self.settings, llm=self._llm,
            output_dir=str(output_dir.relative_to(self.settings.root_path)),
        )
        graph = build_graph(self.settings, service, self._llm)
        return SessionRuntime(session_id, service, graph, {}, output_dir)

    def _purge_expired_locked(self) -> list[SessionRuntime]:
        """在持有 self._lock 时移除过期会话，返回待删磁盘的 runtime 列表。"""
        now = time.monotonic()
        ttl = self.ttl_seconds
        expired_ids = [
            sid for sid, rt in self._sessions.items()
            if (now - rt.last_access) > ttl
        ]
        removed: list[SessionRuntime] = []
        for sid in expired_ids:
            runtime = self._sessions.pop(sid, None)
            if runtime is not None:
                removed.append(runtime)
        return removed

    @staticmethod
    def _remove_output_dirs(runtimes: list[SessionRuntime]) -> None:
        for runtime in runtimes:
            if runtime.output_dir.is_dir():
                shutil.rmtree(runtime.output_dir, ignore_errors=True)

    def purge_expired(self) -> int:
        """主动清理过期会话，返回清理数量。"""
        with self._lock:
            removed = self._purge_expired_locked()
        self._remove_output_dirs(removed)
        return len(removed)

    def get_or_create(self, session_id: str | None = None) -> SessionRuntime:
        with self._lock:
            removed = self._purge_expired_locked()
            if session_id and self.valid_session_id(session_id):
                existing = self._sessions.get(session_id)
                if existing:
                    existing.touch()
                    runtime = existing
                else:
                    runtime = self._create(session_id)
                    self._sessions[session_id] = runtime
            else:
                new_id = str(uuid.uuid4())
                runtime = self._create(new_id)
                self._sessions[new_id] = runtime
        self._remove_output_dirs(removed)
        return runtime

    def get(self, session_id: str) -> SessionRuntime | None:
        with self._lock:
            removed = self._purge_expired_locked()
            runtime = self._sessions.get(session_id)
            if runtime is not None:
                runtime.touch()
        self._remove_output_dirs(removed)
        return runtime

    def reconfigure(self, settings: Settings) -> None:
        """热更新所有现有会话的 settings、LLM 与编译后的图。"""
        try:
            new_llm = build_llm(settings)
        except ValueError:
            new_llm = None
        with self._lock:
            self.settings = settings
            self._llm = new_llm
            runtimes = list(self._sessions.values())
        for runtime in runtimes:
            with runtime.lock:
                runtime.service.settings = settings
                runtime.service.llm = new_llm
                runtime.graph = build_graph(settings, runtime.service, new_llm)

    def delete(self, session_id: str) -> bool:
        with self._lock:
            runtime = self._sessions.pop(session_id, None)
        if runtime and runtime.output_dir.is_dir():
            shutil.rmtree(runtime.output_dir, ignore_errors=True)
        return runtime is not None

    def count(self) -> int:
        with self._lock:
            removed = self._purge_expired_locked()
            n = len(self._sessions)
        self._remove_output_dirs(removed)
        return n


def _with_filters(confirmed: dict, base: dict) -> dict:
    """把求职意向筛选并入确认后的请求，供匹配评分读取（不改搜索词）。"""
    for key in ("city", "filter_city", "filter_role", "filter_salary",
                "filter_availability"):
        value = base.get(key)
        if value and key not in confirmed:
            confirmed[key] = value
    return confirmed


def create_app(settings: Settings | None = None, llm=_UNSET) -> FastAPI:
    settings = settings or load_settings()
    if llm is _UNSET:
        try:
            llm = build_llm(settings)
        except ValueError:
            llm = None
    app = FastAPI(title="Career Copilot", version="1.0.0")
    app.state.settings = settings
    app.state.llm = llm
    app.state.sessions = SessionManager(settings, llm)
    app.state.funnel = FunnelStore(settings.db_path)

    @app.middleware("http")
    async def api_token_guard(request: Request, call_next):
        """可选写接口鉴权；默认不设 token，保持本地单机零配置。"""
        token = (app.state.settings.app_api_token or "").strip()
        path = request.url.path
        method = request.method
        # 公网 demo 默认关闭管理接口：即使没有配置 APP_API_TOKEN，也不能改 .env、
        # 删会话/模板/导入的 JD 或读取运行指标。导入、上传和项目分析属于用户功能，保留。
        admin_write = (
            (method == "POST" and path == "/settings")
            or (method == "DELETE" and (
                path.startswith("/sessions/")
                or path.startswith("/templates/")
                or path.startswith("/jd/imported/")
            ))
        )
        admin_read = path in {"/metrics", "/analytics/funnel"}
        if app.state.settings.demo_mode and (admin_write or admin_read):
            supplied = request.headers.get("x-api-token", "")
            if not token or supplied != token:
                return JSONResponse(
                    {"detail": "演示模式已禁用该管理接口"}, status_code=403
                )
        mutating = method in {"POST", "PUT", "PATCH", "DELETE"}
        if token and mutating and path not in {"/health"}:
            supplied = request.headers.get("x-api-token", "")
            if supplied != token:
                return JSONResponse(
                    {"detail": "缺少或错误的 X-API-Token"}, status_code=401
                )
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        """补齐公网部署的基础安全响应头。"""
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: https:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; font-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        if proto == "https":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    def record_funnel(event: str, session_id: str = "", **meta: Any) -> None:
        """埋点失败不能影响主流程。"""
        try:
            app.state.funnel.record(event, session_id=session_id, **meta)
        except Exception:  # noqa: BLE001 - 分析降级不能影响业务
            pass

    @app.middleware("http")
    async def funnel_middleware(request: Request, call_next):
        """下载在响应层记录；搜索/生成在业务成功点记录，避免把 error 当成功。"""
        response = await call_next(request)
        path = request.url.path
        if (
            response.status_code < 400
            and request.method == "GET"
            and path.startswith("/sessions/")
            and "/files/" in path
        ):
            record_funnel("download", path.split("/")[2])
        return response

    @app.get("/analytics/funnel")
    def funnel(days: int = 30):
        """本机使用漏斗：搜索→生成→下载→投递；不上传任何内容。"""
        return {
            "summary": app.state.funnel.summary(days),
            "recent": app.state.funnel.recent(20),
        }

    @app.post("/analytics/event")
    def client_event(payload: ClientEvent):
        """前端事件白名单：只记录界面动作，不接收简历正文或个人信息。"""
        if payload.event not in CLIENT_EVENTS:
            raise HTTPException(status_code=400, detail="unknown analytics event")
        if len(json.dumps(payload.meta, ensure_ascii=False)) > 1000:
            raise HTTPException(status_code=400, detail="analytics meta too large")
        record_funnel(payload.event, payload.session_id, **payload.meta)
        return {"ok": True, "event": payload.event}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/health")
    def health():
        status = key_status(app.state.settings)
        return {
            "status": "ok", "version": "1.0.0",
            "model": "demo" if app.state.settings.demo_mode else status["model"],
            "demo_mode": bool(app.state.settings.demo_mode),
            "search_source": status["search_provider"],
            "session_ttl_seconds": app.state.sessions.ttl_seconds,
            "active_sessions": app.state.sessions.count(),
        }

    @app.get("/metrics")
    def metrics():
        """运行指标：成功率、p50/p95、token/成本、按节点耗时。"""
        try:
            return TraceStore(app.state.settings.db_path).metrics()
        except Exception as exc:
            return {"runs": 0, "spans": 0, "success_rate": 0,
                    "p50_ms": 0, "p95_ms": 0, "error": str(exc)}

    @app.post("/jd/import")
    def import_job_description(payload: JdImportRequest):
        """粘贴 JD 正文，结构化并持久化；随后可直接用于匹配/生成。"""
        try:
            parsed = import_jd(
                payload.text, payload.title, payload.company,
                llm=app.state.llm, settings=app.state.settings,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        repository = SearchRepository(app.state.settings.db_path)
        jd_id = repository.save_imported_jd(parsed)
        parsed["id"] = jd_id
        return parsed

    @app.get("/jd/imported")
    def list_imported_job_descriptions(limit: int = 50):
        repository = SearchRepository(app.state.settings.db_path)
        return {"items": repository.list_imported_jds(max(1, min(limit, 200)))}

    @app.delete("/jd/imported/{jd_id}")
    def delete_imported_job_description(jd_id: int):
        repository = SearchRepository(app.state.settings.db_path)
        if not repository.delete_imported_jd(jd_id):
            raise HTTPException(404, "JD 不存在")
        return {"id": jd_id, "deleted": True}

    @app.post("/keywords", response_model=KeywordsResponse)
    def prepare_keywords_endpoint(payload: KeywordsRequest):
        """第一阶段：解读或接收关键词，只返回候选，绝不联网搜索。"""
        runtime = app.state.sessions.get_or_create(payload.session_id)
        try:
            prepared = prepare_keywords(
                payload.description, runtime.service.llm, app.state.settings
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        runtime.state["pending_keywords"] = prepared
        source_note = (
            "已识别为直接关键词" if prepared["source"] == "direct"
            else "已根据描述解读出关键词"
        )
        return KeywordsResponse(
            session_id=runtime.session_id,
            source=prepared["source"],
            keywords=prepared["keywords"],
            request=prepared["request"],
            tokens=prepared["tokens"],
            trusted_sites=all_trusted_sites(),
            message=f"{source_note}，请确认或修改后再搜索；搜索会优先召回正规招聘站点。",
        )

    @app.post("/run", response_model=RunResponse)
    def run(request: RunRequest):
        runtime = app.state.sessions.get_or_create(request.session_id)
        started = time.perf_counter()
        with runtime.lock:
            try:
                # 自由文本与结构化字段至少要有一个
                if (not app.state.settings.demo_mode
                        and not request.profile.strip() and not request.profile_fields):
                    return RunResponse(
                        session_id=runtime.session_id, query="", mode="",
                        stage="error", jobs=[], matches=[], resumes=[],
                        files=[], latency_ms=0,
                        error="请至少填写个人背景（自由文本）或结构化字段。",
                    )
                base_request: dict[str, Any] = {}
                if request.search_limit is not None:
                    base_request["limit"] = request.search_limit
                if request.search_freshness:
                    base_request["freshness"] = request.search_freshness
                if request.filter_city.strip():
                    base_request["city"] = request.filter_city.strip()
                    base_request["filter_city"] = request.filter_city.strip()
                if request.filter_role.strip():
                    base_request["filter_role"] = request.filter_role.strip()
                if request.filter_salary.strip():
                    base_request["filter_salary"] = request.filter_salary.strip()
                if request.filter_availability.strip():
                    base_request["filter_availability"] = request.filter_availability.strip()
                confirmed = (
                    confirm_keywords(request.keywords, request.description,
                                     runtime.service.settings, base_request)
                    if request.keywords.strip() else None
                )
                if confirmed is not None:
                    _with_filters(confirmed, base_request)
                state = run_pipeline(
                    runtime.graph, request.description, request.profile,
                    runtime.service.settings.agent_recursion_limit,
                    project_urls=request.project_urls,
                    template_path=request.template_path,
                    template_id=request.template_id,
                    answers=request.answers,
                    confirmed_request=confirmed,
                    profile_fields=request.profile_fields,
                    confirmed_highlights=request.highlights,
                    attribution=request.attribution,
                )
                runtime.state = state
                files = runtime.service.files()
                # 流水线导出后重新列目录，确保文件名同步
                if not files:
                    files = [
                        {"name": item["name"], "size": 0}
                        for item in state.get("files", [])
                    ]
                query = state.get("request", {}).get("query", "")
                record_funnel(
                    "search",
                    runtime.session_id,
                    result_count=len(state.get("jobs", [])),
                )
                if state.get("stage") == "resume_ready" or state.get("packages"):
                    record_funnel("resume", runtime.session_id)
                return RunResponse(
                    session_id=runtime.session_id,
                    query=query,
                    keywords=query,
                    mode=state.get("mode", ""),
                    stage=state.get("stage", ""),
                    jobs=state.get("jobs", []),
                    job_cards=runtime.service.job_cards(),
                    matches=state.get("matches", []),
                    # 流水线状态里是 packages，之前误读 resumes 导致简历页恒为空
                    resumes=state.get("packages", []),
                    files=files,
                    projects=state.get("projects", []),
                    template=state.get("template"),
                    questions=state.get("questions", []),
                    proposed_highlights=state.get("proposed_highlights", []),
                    query_variants=runtime.service.last_query_variants,
                    trusted_count=runtime.service.last_trusted_count,
                    trusted_sites=all_trusted_sites(),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    warnings=state.get("warnings") or runtime.service.last_warnings,
                )
            except Exception as exc:  # noqa: BLE001 - Web 层统一转可读错误
                return RunResponse(
                    session_id=runtime.session_id,
                    query="", mode="", stage="error",
                    jobs=[], matches=[], resumes=[], files=[],
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    warnings=runtime.service.last_warnings,
                    error=str(exc),
                )

    @app.post("/search", response_model=RunResponse)
    def search_endpoint(request: SearchRequest):
        """搜索阶段：召回岗位 + 结构化匹配标签，不解析完整 JD、不生成简历。"""
        runtime = app.state.sessions.get_or_create(request.session_id)
        started = time.perf_counter()
        with runtime.lock:
            try:
                profile_text = _profile_text(request.profile, request.profile_fields)
                if not profile_text and not app.state.settings.demo_mode:
                    return RunResponse(
                        session_id=runtime.session_id, query="", mode="",
                        stage="error", jobs=[], matches=[], resumes=[], files=[],
                        latency_ms=0,
                        error="请至少填写个人背景（自由文本）或结构化字段。",
                    )
                base_request = _search_request(
                    request.search_limit, request.search_freshness, request.filter_role,
                    request.filter_city, request.filter_salary, request.filter_availability,
                )
                confirmed = (
                    confirm_keywords(request.keywords, request.description,
                                     runtime.service.settings, base_request)
                    if request.keywords.strip()
                    else parse_user_request(
                        request.description, runtime.service.llm,
                        runtime.service.settings,
                    )
                )
                _with_filters(confirmed, base_request)
                confirmed["hide_applied"] = request.hide_applied
                confirmed["hide_skipped"] = request.hide_skipped
                confirmed["trusted_only"] = request.trusted_only
                confirmed["min_match_score"] = request.min_match_score
                confirmed["candidate_id"] = request.candidate_id
                runtime.service.search_only(
                    confirmed, profile_text,
                    profile_fields=request.profile_fields,
                    answers=request.answers,
                    confirmed_highlights=request.highlights,
                    attribution=request.attribution,
                    project_urls=request.project_urls,
                )
                record_funnel(
                    "search",
                    runtime.session_id,
                    result_count=len(runtime.service.last_results or []),
                )
                return RunResponse(
                    session_id=runtime.session_id,
                    query=runtime.service.last_query,
                    keywords=runtime.service.last_query,
                    mode=runtime.service.last_mode,
                    stage="searched",
                    jobs=runtime.service.last_results,
                    job_cards=runtime.service.job_cards(),
                    matches=runtime.service.last_matches,
                    resumes=[],
                    files=[],
                    projects=runtime.service.last_projects,
                    query_variants=runtime.service.last_query_variants,
                    trusted_count=runtime.service.last_trusted_count,
                    requested_limit=int(request.search_limit or 10),
                    returned_count=len(runtime.service.last_results),
                    fallback_links=runtime.service.search_fallback_links(),
                    trusted_sites=all_trusted_sites(),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    warnings=runtime.service.last_warnings,
                )
            except Exception as exc:  # noqa: BLE001 - Web 层统一转可读错误
                return RunResponse(
                    session_id=runtime.session_id, query="", mode="", stage="error",
                    jobs=[], matches=[], resumes=[], files=[],
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    warnings=runtime.service.last_warnings,
                    error=str(exc),
                )

    @app.get("/jobs/feedback")
    def list_job_feedback(candidate_id: str = "default"):
        """当前候选人的已投递 / 不感兴趣 / 已准备记录。"""
        repository = SearchRepository(app.state.settings.db_path)
        return {"items": repository.feedback_records(candidate_id)}

    @app.post("/jobs/feedback")
    def set_job_feedback(payload: FeedbackRequest):
        """标记岗位状态；status 为空表示撤销。"""
        if payload.status not in {"", "applied", "skipped", "prepared"}:
            raise HTTPException(400, "不支持的状态")
        repository = SearchRepository(app.state.settings.db_path)
        if not payload.status:
            repository.clear_feedback(payload.external_id, payload.candidate_id)
        else:
            repository.set_feedback(
                payload.external_id,
                payload.status,
                url=payload.url,
                title=payload.title,
                company=payload.company,
                note=payload.note,
                candidate_id=payload.candidate_id,
            )
            if payload.status == "applied":
                try:
                    app.state.funnel.record("applied")
                except Exception:  # 埋点失败不影响反馈
                    pass
        return {
            "external_id": payload.external_id,
            "status": payload.status,
            "candidate_id": payload.candidate_id,
        }

    @app.post("/prepare")
    def prepare_generation(payload: PrepareRequest):
        """生成前准备：返回实习候选工作项 + 项目归属素材。"""
        runtime = app.state.sessions.get(payload.session_id)
        if runtime is None:
            raise HTTPException(404, "会话不存在或已过期，请重新搜索岗位")
        with runtime.lock:
            return runtime.service.prepare_generation(
                payload.indexes, payload.urls, payload.profile_fields
            )

    @app.post("/resume", response_model=RunResponse)
    def resume_endpoint(request: ResumeRequest):
        """生成阶段：只对选中岗位生成定向简历，或用多个岗位的共性生成通用底稿。"""
        runtime = app.state.sessions.get(request.session_id)
        if runtime is None and request.jd_ids:
            # 手动导入 JD 不要求先搜索，允许为它新建一个会话
            runtime = app.state.sessions.get_or_create(request.session_id)
        if runtime is None:
            raise HTTPException(404, "会话不存在或已过期，请重新搜索岗位")
        started = time.perf_counter()
        with runtime.lock:
            try:
                profile_text = _profile_text(request.profile, request.profile_fields)
                imported_jds = []
                if request.jd_ids:
                    repository = SearchRepository(app.state.settings.db_path)
                    for jd_id in request.jd_ids:
                        imported = repository.get_imported_jd(jd_id)
                        if imported:
                            imported_jds.append(imported)
                    if len(imported_jds) != len(set(request.jd_ids)):
                        raise HTTPException(400, "部分导入 JD 不存在")
                packages = runtime.service.generate_resumes(
                    profile_text,
                    indexes=request.indexes,
                    urls=request.urls,
                    mode=request.mode,
                    profile_fields=request.profile_fields,
                    answers=request.answers,
                    template_path=request.template_path,
                    template_id=request.template_id,
                    confirmed_highlights=request.highlights,
                    attribution=request.attribution,
                    project_urls=request.project_urls,
                    extra_notes=request.extra_notes,
                    zero_experience=request.zero_experience,
                    force=request.force,
                    imported_jds=imported_jds,
                )
                runtime.service.export_all()
                questions = runtime.service.prepare_questions(
                    profile_text,
                    job=(runtime.service.last_jds or [{}])[0],
                    answers=runtime.service.last_answers,
                    profile_fields=request.profile_fields,
                    attribution=request.attribution,
                )
                if packages:
                    record_funnel("resume", runtime.session_id)
                return RunResponse(
                    session_id=runtime.session_id,
                    query=runtime.service.last_query,
                    keywords=runtime.service.last_query,
                    mode=runtime.service.last_mode,
                    stage="resume_ready",
                    jobs=runtime.service.last_results,
                    job_cards=runtime.service.job_cards(),
                    matches=runtime.service.last_matches,
                    resumes=packages,
                    files=runtime.service.files(),
                    projects=runtime.service.last_projects,
                    template=runtime.service.last_template,
                    questions=questions,
                    proposed_highlights=runtime.service.last_proposed_highlights,
                    query_variants=runtime.service.last_query_variants,
                    trusted_count=runtime.service.last_trusted_count,
                    trusted_sites=all_trusted_sites(),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    warnings=runtime.service.last_warnings,
                )
            except Exception as exc:  # noqa: BLE001 - Web 层统一转可读错误
                return RunResponse(
                    session_id=runtime.session_id, query="", mode="", stage="error",
                    jobs=[], matches=[], resumes=[], files=[],
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    warnings=runtime.service.last_warnings,
                    error=str(exc),
                )

    @app.post("/resume/stream")
    def resume_stream(request: ResumeRequest):
        """SSE 版生成接口：先发 start，再发 done/error，便于前端显示进度。"""
        def events():
            yield "event: start\ndata: " + json.dumps(
                {"session_id": request.session_id}, ensure_ascii=False
            ) + "\n\n"
            result = resume_endpoint(request)
            payload = result.model_dump()
            event = "error" if payload.get("stage") == "error" else "done"
            yield f"event: {event}\ndata: " + json.dumps(
                payload, ensure_ascii=False, default=str
            ) + "\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/upload-template")
    async def upload_template(file: UploadFile = File(...)):
        """上传简历模板文件，返回解析出的结构画像与保存路径。"""
        allowed = {".pdf", ".docx", ".xlsx", ".txt", ".md",
                   ".png", ".jpg", ".jpeg", ".webp", ".bmp"}
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in allowed:
            raise HTTPException(400, f"不支持的模板格式：{suffix}")
        content = await file.read()
        if len(content) > 20 * 1024 * 1024:
            raise HTTPException(400, "模板文件不能超过 20MB")
        current_settings = app.state.settings
        base = store_dir(current_settings)
        saved = current_settings.output_path(f"data/templates/{uuid.uuid4()}{suffix}")
        saved.write_bytes(content)
        preview_rel = ""
        if suffix == ".pdf":
            try:
                import pdfplumber

                preview_path = saved.with_suffix(".png")
                with pdfplumber.open(saved) as pdf:
                    pdf.pages[0].to_image(resolution=100).save(str(preview_path))
                preview_rel = str(preview_path.relative_to(base))
            except Exception:  # noqa: BLE001 - 预览失败不影响模板保存
                preview_rel = ""
        profile = parse_template(saved, current_settings, app.state.sessions._llm)
        entry = register_user_template(
            base, saved, file.filename or saved.name,
            preview=preview_rel,
            sections=profile.sections,
            field_labels=profile.field_labels,
        )
        payload = {
            "id": entry["id"],
            "name": entry["name"],
            "path": str(saved.relative_to(current_settings.root_path)).replace("\\", "/"),
            "source_name": profile.source_name,
            "sections": profile.sections,
            "field_labels": profile.field_labels,
            "style_notes": profile.style_notes,
            "warnings": profile.warnings,
        }
        if preview_rel:
            payload["preview_url"] = f"/templates/{entry['id']}/preview"
        return payload

    @app.get("/company-logos/{filename}")
    def company_logo(filename: str):
        """本地企业 logo 资产，仅允许读取 knowledge/company_logos 下的文件。"""
        from career_copilot.company_brand import LOGO_DIR

        if not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:png|jpg|jpeg|webp)", filename):
            raise HTTPException(404, "logo 不存在")
        path = LOGO_DIR / filename
        if not path.is_file():
            raise HTTPException(404, "logo 不存在")
        return FileResponse(path)

    @app.get("/templates")
    def list_templates():
        """可选简历模板：内置模板 + 已存档的上传模板（含预览地址）。"""
        settings_now = app.state.settings
        items = []
        for preset in builtin_templates():
            items.append({
                **preset,
                "kind": "builtin",
                "preview_url": f"/templates/{preset['id']}/preview",
                "file_url": f"/templates/{preset['id']}/file",
            })
        for entry in list_user_templates(store_dir(settings_now)):
            if entry.get("preview"):
                entry["preview_url"] = f"/templates/{entry['id']}/preview"
            if str(entry.get("suffix") or "").lower() == ".pdf":
                entry["file_url"] = f"/templates/{entry['id']}/file"
            items.append(entry)
        return {"templates": items}

    @app.get("/templates/{template_id}/preview")
    def template_preview(template_id: str):
        """模板预览图（内置模板为静态缩略图，上传 PDF 为首页快照）。"""
        path = builtin_template_asset(template_id, "thumbnail")
        if path is None:
            path = resolve_user_template_preview(
                store_dir(app.state.settings), template_id
            )
        if path is None:
            raise HTTPException(404, "模板预览不存在")
        return FileResponse(path, media_type="image/png")

    @app.get("/templates/{template_id}/file")
    def template_file(template_id: str):
        """模板 PDF 原件，用于弹窗内直接预览版式。"""
        path = builtin_template_asset(template_id, "sample")
        if path is None:
            candidate = resolve_user_template(
                store_dir(app.state.settings), template_id
            )
            path = candidate if candidate and candidate.suffix.lower() == ".pdf" else None
        if path is None:
            raise HTTPException(404, "该模板没有可在线预览的 PDF")
        return FileResponse(path, media_type="application/pdf")

    @app.delete("/templates/{template_id}")
    def delete_template(template_id: str):
        """删除「我的模板」中的模板（内置模板不可删除）。"""
        if builtin_template_path(template_id):
            raise HTTPException(400, "内置模板不能删除")
        if not delete_user_template(store_dir(app.state.settings), template_id):
            raise HTTPException(404, "模板不存在或已删除")
        return {"deleted": True, "id": template_id}

    @app.post("/analyze-project")
    def analyze_project_endpoint(payload: dict):
        """单独解读一个项目地址，返回客观画像；用于正式生成前先确认。"""
        url = str(payload.get("url") or "").strip()
        if not url:
            raise HTTPException(400, "项目地址不能为空")
        try:
            snapshot = fetch_project(url, app.state.settings)
            profile = analyze_project(snapshot, app.state.sessions._llm, app.state.settings)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return profile

    @app.get("/settings")
    def get_settings():
        """返回密钥就绪状态与运行信息，不含明文密钥。"""
        return key_status(app.state.settings)

    @app.post("/settings")
    def save_settings(payload: dict):
        """写入 .env 并热更新所有现有会话。"""
        updates = {k: v for k, v in payload.items() if k in ENV_WRITABLE_KEYS}
        if not updates:
            raise HTTPException(400, "没有可更新的配置项（仅支持白名单内的键）")
        provider = str(updates.get("LLM_PROVIDER") or "").strip().lower()
        if provider and provider not in LLM_PROVIDERS:
            raise HTTPException(400, f"不支持的大模型服务：{provider}")
        search = str(
            updates.get("SEARCH_PROVIDER") or updates.get("SEARCH_SOURCE") or ""
        ).strip().lower()
        if search and search not in SEARCH_PROVIDERS:
            raise HTTPException(400, f"不支持的搜索服务：{search}")
        update_env_file(updates, app.state.settings)
        new_settings = load_settings()
        app.state.settings = new_settings
        app.state.sessions.reconfigure(new_settings)
        return {
            "saved": list(updates.keys()),
            "status": key_status(new_settings),
            "note": "已写入 .env，并已更新所有现有会话，无需重启。",
        }

    @app.delete("/sessions/{session_id}")
    def delete_session(session_id: str):
        return {"deleted": app.state.sessions.delete(session_id)}

    @app.get("/sessions/{session_id}/files/{filename}")
    def download(session_id: str, filename: str):
        if not SessionManager.valid_session_id(session_id):
            raise HTTPException(400, "无效的会话 ID")
        if filename not in DOWNLOAD_NAMES:
            raise HTTPException(404, "文件不存在")
        runtime = app.state.sessions.get(session_id)
        if runtime is None:
            raise HTTPException(404, "会话不存在或已过期")
        path = runtime.output_dir / filename
        if not path.is_file():
            raise HTTPException(404, "文件不存在")
        media_type = MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")
        download_name = _download_name(runtime, filename)
        return FileResponse(path, filename=download_name, media_type=media_type)

    return app


app = create_app()


def serve() -> None:
    import uvicorn

    uvicorn.run("web.main:app", host=Settings().app_host, port=Settings().app_port)
