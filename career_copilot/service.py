"""应用服务层：搜索 -> JD 解析 -> 匹配 -> 简历生成 -> 导出。

每个会话持有独立实例，避免跨会话数据串台。真实接口失败时不回退 demo。
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from career_copilot.analysis import CITY_NAMES
from career_copilot.clarify import build_questions, profile_fields_to_text
from career_copilot.config import Settings
from career_copilot.demo_data import (
    DEMO_CONTACT,
    DEMO_NAME,
    DEMO_PROFILE,
    build_demo_resume,
    demo_jds,
    demo_search_rows,
)
from career_copilot.exporters import write_report, write_resume
from career_copilot.fit_gate import assess_fit, gate_allows
from career_copilot.highlights import highlights_to_text, mine_highlights
from career_copilot.jd import (
    clean_job_title,
    is_company_like,
    jd_fallback,
    jd_from_row,
    title_from_query,
)
from career_copilot.match_score import (
    best_degree,
    build_family_jd,
    detect_hard_filters,
    score_match,
    years_from_periods,
)
from career_copilot.observability import TraceStore
from career_copilot.project import analyze_project, fetch_project, project_profile_to_text
from career_copilot.query_expansion import expand_job_queries
from career_copilot.ranking import rank_results
from career_copilot.resume import generate_resume
from career_copilot.resume_knowledge import load_resume_knowledge
from career_copilot.rule_library import (
    build_rule_context,
    load_rule_library,
    rules_to_text,
    select_rules,
)
from career_copilot.scaffold import scaffold_experience
from career_copilot.sources import (
    bocha_search,
    demo_results,
    serper_search,
    stable_external_id,
    tavily_search,
)
from career_copilot.storage import SearchRepository
from career_copilot.template import (
    DEFAULT_LAYOUT,
    builtin_template_layout,
    builtin_template_path,
    parse_template,
)
from career_copilot.template_fill import fill_docx_template
from career_copilot.template_store import resolve_user_template, store_dir
from career_copilot.trusted_sites import (
    TRUSTED_JOB_SITES,
    annotate_results,
    site_info,
    site_search_url,
    trusted_queries,
)
from career_copilot.utils import now_text

CATEGORIES = {"jobs", "products", "general"}
FRESHNESS_VALUES = {"noLimit", "oneDay", "oneWeek", "oneMonth", "oneYear"}

_DISCUSSION_LINK_MARKS = (
    "/discuss/", "/question/", "/article/", "/post/", "/news/",
    "/wiki/", "/baike/", "/wenku/", "/forum/", "/topic/", "/answer/",
)
_COMPANY_LINK_MARKS = ("/companys/", "/company/")
_OTHER_LINK_MARKS = ("/job_pk/", "/job_pk?")
_JOB_LINK_MARKS = (
    "/job/", "/jobs/", "/zhaopin/", "/position/", "/careers/",
    "/campus/", "/intern/",
)


def job_link_kind(url: str) -> str:
    """粗分岗位链接类型，避免把讨论页/公司页默默当成岗位原文。"""
    lowered = str(url or "").lower()
    if any(mark in lowered for mark in _OTHER_LINK_MARKS):
        return "other"
    if any(mark in lowered for mark in _DISCUSSION_LINK_MARKS):
        return "discussion"
    if any(mark in lowered for mark in _COMPANY_LINK_MARKS):
        return "company"
    if any(mark in lowered for mark in _JOB_LINK_MARKS):
        return "job"
    return "unknown"


def _site_search_fallback(url: str, query: str) -> str:
    """原链接是聚合页/讨论页/公司页时，回到该站内搜索继续找岗位。"""
    info = site_info(url)
    host = str(info.get("site_domain") or "")
    for site in TRUSTED_JOB_SITES:
        domain = str(site.get("domain") or "")
        if host == domain or host.endswith("." + domain):
            return site_search_url(site, query)
    return ""


class CareerService:
    """单个会话的业务服务：所有状态都在实例内，不共享。"""

    def __init__(
        self,
        settings: Settings,
        llm=None,
        repository: SearchRepository | None = None,
        output_dir: str = "exports/sessions/default",
    ):
        self.settings = settings
        self.llm = llm
        self.repository = repository or SearchRepository(settings.db_path)
        try:
            self.trace = TraceStore(settings.db_path)
        except Exception:
            self.trace = None
        self.output_dir = output_dir
        self.last_results: list[dict] = []
        self.last_jds: list[dict] = []
        self.last_light_jds: list[dict] = []
        self.last_matches: list[dict] = []
        self.last_resumes: list[dict] = []
        self.last_query = ""
        self.last_category = "jobs"
        self.last_mode = ""
        self.last_profile = ""
        self.last_match_profile = ""
        self.last_prefs: dict = {}
        self.last_target_index = 0
        self.last_projects: list[dict] = []
        self.last_template = None
        self.last_answers: dict = {}
        self.last_questions: list[dict] = []
        self.last_request: dict = {}
        self.last_trusted_count = 0
        self.last_query_variants: list[str] = []
        self.last_warnings: list[str] = []
        self.last_project_errors: list[str] = []
        self.last_name = ""
        self.last_contact: dict[str, str] = {}
        self.last_proposed_highlights: list[dict] = []
        self.last_confirmed_highlights: list[dict] = []
        self.last_attribution: dict = {}
        self.last_intent: dict = {}
        self.last_generation_kind = ""
        self._jd_cache: dict[str, dict] = {}
        self._scaffold_cache: dict[tuple, list[dict]] = {}
        self._project_urls: list[str] = []
        self._highlight_source_url = ""

    def _output_path(self, filename: str) -> Path:
        return self.settings.output_path(str(Path(self.output_dir) / filename))

    @contextmanager
    def _span(self, name: str):
        """记录一个可选 span；trace 不可用时零开销跳过。"""
        run_id = getattr(self, "_trace_run_id", "")
        if not run_id or self.trace is None:
            yield {}
            return
        with self.trace.span(run_id, name) as meta:
            yield meta

    def _apply_profile_identity(self, profile_fields: dict | None) -> None:
        """把结构化档案里的姓名与联系方式落到当前会话，供简历头部与导出使用。"""
        fields = profile_fields or {}
        self.last_name = str(fields.get("name") or "").strip()
        self.last_contact = {
            key: str(fields.get(key) or "").strip()
            for key in ("phone", "email", "wechat", "homepage")
            if str(fields.get(key) or "").strip()
        }

    @staticmethod
    def _profile_intent(profile_fields: dict | None) -> dict:
        """求职意向：只写入简历头部，不参与搜索。"""
        fields = profile_fields or {}
        intent = {}
        for key in ("intended_role", "intended_city", "intended_salary", "availability"):
            value = str(fields.get(key) or "").strip()
            if value:
                intent[key] = value
        return intent

    @staticmethod
    def _dedupe(rows: list[dict]) -> list[dict]:
        """按规范化 URL 合并多次查询的结果；同一网页保留摘要更完整的一条。"""
        merged: dict[str, dict] = {}
        for row in rows or []:
            url = str(row.get("url") or "").strip()
            if not url:
                continue
            key = stable_external_id(url)
            existing = merged.get(key)
            if existing is None or len(str(row.get("summary") or "")) > len(
                str(existing.get("summary") or "")
            ):
                merged[key] = row
        return list(merged.values())

    @staticmethod
    def _seen_label(is_new: bool, last_seen_at: str) -> str:
        """把「第一次/最近一次搜到」转成前端可直接展示的短标签。"""
        if is_new or not last_seen_at:
            return "首次搜到"
        try:
            seen = datetime.fromisoformat(last_seen_at)
        except ValueError:
            return "搜到过"
        now = datetime.now(seen.tzinfo) if seen.tzinfo else datetime.now()
        days = (now - seen).days
        if days <= 0:
            return "今天已搜到"
        if days == 1:
            return "昨天搜到过"
        return f"{days} 天前搜到过"

    def set_feedback(self, external_id: str, status: str, url: str = "",
                     title: str = "", company: str = "", note: str = "",
                     candidate_id: str = "default") -> None:
        """标记岗位状态；status 为空表示撤销。"""
        if not str(external_id or "").strip():
            raise ValueError("external_id 不能为空")
        if not status:
            self.repository.clear_feedback(external_id, candidate_id)
            return
        self.repository.set_feedback(
            external_id, status, url=url, title=title, company=company,
            note=note, candidate_id=candidate_id,
        )

    def search(self, request: dict) -> tuple[list[dict], str]:
        """按确认后的关键词搜索：主流查询 + 正规站点定向查询 → 去重 → 标注 → 排序。

        每条结果都必须带可点击的 http(s) 链接；站点分级由 annotate_results 补齐，
        正规招聘站点在 rank_results 中获得加权，低质信息源被降权或过滤。
        """
        query = str(request.get("query") or "").strip()
        if not query:
            raise ValueError("搜索词不能为空")
        category = str(request.get("category") or "jobs")
        if category not in CATEGORIES:
            raise ValueError(f"不支持的搜索分类：{category}")
        limit = max(1, min(int(request.get("limit") or 10), self.settings.search_max_limit))
        freshness = str(request.get("freshness") or "noLimit")
        if freshness not in FRESHNESS_VALUES:
            raise ValueError(f"不支持的时间范围：{freshness}")

        queries = expand_job_queries(
            query,
            city=str(request.get("filter_city") or request.get("city") or ""),
            role=str(request.get("filter_role") or ""),
            max_variants=self.settings.search_query_variants,
        )
        if self.settings.trusted_site_search and self.settings.trusted_site_query_count > 0:
            for variant in trusted_queries(query, self.settings.trusted_site_query_count):
                if variant not in queries:
                    queries.append(variant)
        self.last_query_variants = queries

        started_at = now_text()
        mode = ""
        provider = self.settings.active_search_provider
        if provider not in {"auto", "bocha", "tavily", "serper", "demo"}:
            raise ValueError(f"不支持的搜索服务：{provider}")
        if provider == "auto":
            provider = next(
                (name for name in ("bocha", "tavily", "serper")
                 if getattr(self.settings, f"{name}_api_key").strip()),
                "demo",
            )
        if provider == "demo":
            results = (
                demo_search_rows(query, category, min(limit, 3))
                if self.settings.demo_mode
                else demo_results(query, category, limit)
            )
            mode = "demo（离线演示，链接指向招聘站站内搜索页）"
        else:
            search_functions = {
                "bocha": bocha_search,
                "tavily": tavily_search,
                "serper": serper_search,
            }
            results = []
            for index, variant in enumerate(queries):
                try:
                    results.extend(search_functions[provider](
                        variant, category, limit, freshness, self.settings
                    ))
                except Exception as exc:
                    self.repository.record_run(
                        provider, variant, category, limit, freshness,
                        started_at, "error", str(exc),
                    )
                    if index == 0:
                        # 真实主查询失败不能静默降级成 demo。
                        self.last_results = []
                        self.last_mode = ""
                        raise ValueError(
                            f"{provider} 主搜索失败，未降级为演示数据：{exc}。"
                            "请检查对应 API Key 和网络，或在设置中切换其他搜索服务。"
                        ) from exc
                    self.last_warnings.append(f"{provider} 定向查询失败：{variant}：{exc}")
            mode = f"{provider}（{len(queries)} 组查询：主查询 + 正规站点定向）"

        annotated = annotate_results(self._dedupe(results))
        ranked, dropped = rank_results(annotated, query, category)
        if bool(request.get("trusted_only", False)):
            trusted_ranked = [row for row in ranked if row.get("is_trusted")]
            if trusted_ranked:
                ranked = trusted_ranked
            else:
                self.last_warnings.append(
                    "「只看正规招聘站」没有命中，已自动放宽为全部来源；"
                    "可取消该选项或更换关键词。"
                )
        ids = [str(row.get("external_id") or "") for row in ranked]
        seen = self.repository.seen_map(ids)
        candidate_id = str(request.get("candidate_id") or "default")
        feedback = self.repository.feedback_map(ids, candidate_id)
        for row in ranked:
            key = str(row.get("external_id") or "")
            history = seen.get(key) or {}
            row["is_new"] = not history
            row["first_seen_at"] = history.get("first_seen_at") or started_at
            row["last_seen_at"] = history.get("last_seen_at") or started_at
            row["seen_label"] = self._seen_label(row["is_new"], row["last_seen_at"])
            item = feedback.get(key) or {}
            row["feedback_status"] = str(item.get("status") or "")
            row["feedback_note"] = str(item.get("note") or "")

        # 先入库（保留历史），再按用户选择隐藏已投递/已忽略
        self.repository.save_results(ranked, query, category, limit, freshness)
        hide_applied = bool(request.get("hide_applied", False))
        hide_skipped = bool(request.get("hide_skipped", False))
        visible = [
            row for row in ranked
            if not (
                (hide_applied and row.get("feedback_status") == "applied")
                or (hide_skipped and row.get("feedback_status") == "skipped")
            )
        ]
        hidden_inactive = len(ranked) - len(visible)
        ranked = visible[:limit]
        if len(ranked) < limit:
            self.last_warnings.append(
                f"请求 {limit} 条，当前搜索源实际返回 {len(ranked)} 条；"
                "已启用同义岗位查询和正规站点定向查询，仍不足时请换关键词或直接用 BOSS/智联站内搜索。"
            )
        if not ranked:
            if hidden_inactive:
                raise ValueError(
                    "搜索结果都已标记为已投递/已忽略。"
                    "可在「搜索设置」里勾选「包含已投递/已忽略」或更换关键词后再试。"
                )
            raise ValueError(
                "搜索结果为空或全部被过滤。"
                "可尝试：更换/放宽关键词、扩大时间范围（freshness）、"
                "确认 TRUSTED_SITE_SEARCH 与站点白名单，或检查搜索 API 是否返回结果。"
            )

        self.last_results = ranked
        self.last_query = query
        self.last_category = category
        self.last_request = dict(request)
        self.last_trusted_count = sum(1 for row in ranked if row.get("is_trusted"))
        self.last_mode = (
            f"{mode}；正规站点 {self.last_trusted_count}/{len(ranked)} 条；"
            f"相关性过滤 {dropped} 条"
            + (f"；已投递/忽略隐藏 {hidden_inactive} 条" if hidden_inactive else "")
        )
        return ranked, self.last_mode

    def search_fallback_links(self) -> list[dict]:
        """搜索源不足时，给出可点击的平台站内搜索，不让用户卡在空结果里。"""
        query = str(self.last_query or "").strip()
        if not query:
            return []
        return [
            {"name": site["name"], "url": site_search_url(site, query)}
            for site in TRUSTED_JOB_SITES[:6]
        ]

    def job_cards(self) -> list[dict]:
        """把搜索结果、JD 画像、匹配分析合并成前端可直接渲染的岗位卡片。

        每条卡片都包含出处链接与可点击入口。已解析 JD 的结果用结构化画像；
        其余结果用规则从标题/摘要抽取轻量画像（不联网、不调模型），
        保证「全部岗位」都有尽量完整的信息，而不是只有前几条有。
        """
        jd_map = {str(jd.get("url") or ""): jd for jd in self.last_jds}
        match_map = {str(match.get("url") or ""): match for match in self.last_matches}
        cards: list[dict] = []
        for index, row in enumerate(self.last_results, 1):
            url = str(row.get("url") or "")
            jd = jd_map.get(url)
            if jd is None:
                text = "\n".join(
                    str(row.get(key) or "")
                    for key in ("title", "summary", "snippet")
                )
                jd = jd_fallback(text)
                jd["url"] = url
            match = match_map.get(url, {})
            fit = match.get("fit") or assess_fit(match, jd)
            link_kind = job_link_kind(url)
            fallback_url = _site_search_fallback(url, self.last_query)
            raw_title = clean_job_title(str(row.get("title") or ""))
            if (
                not raw_title
                or raw_title in CITY_NAMES
                or is_company_like(raw_title)
                or len(raw_title) <= 2
            ):
                parsed_title = clean_job_title(str(jd.get("title") or ""))
                if (
                    not parsed_title
                    or parsed_title in CITY_NAMES
                    or parsed_title in {"目标岗位", "岗位"}
                    or is_company_like(parsed_title)
                ):
                    parsed_title = title_from_query(self.last_query)
                raw_title = parsed_title or raw_title or "目标岗位"
            cards.append({
                "index": index,
                "title": raw_title,
                "company": str(jd.get("company") or row.get("site_name") or ""),
                "city": str(jd.get("city") or row.get("city") or ""),
                "salary": str(jd.get("salary") or ""),
                "experience": str(jd.get("experience") or ""),
                "education": str(jd.get("education") or ""),
                "skills": list(jd.get("skills") or []),
                "responsibilities": list(jd.get("responsibilities") or []),
                "requirements": list(jd.get("requirements") or []),
                "highlights": list(jd.get("highlights") or []),
                "snippet": str(row.get("snippet") or ""),
                "summary": str(row.get("summary") or ""),
                "url": url,
                "link_kind": link_kind,
                "fallback_url": fallback_url,
                "link_warning": (
                    "这是讨论/资讯页，不一定是岗位详情"
                    if link_kind == "discussion"
                    else "这是公司页，不一定是具体岗位"
                    if link_kind == "company"
                    else "这是聚合/比较页，不是岗位详情"
                    if link_kind == "other"
                    else ""
                ),
                "external_id": str(row.get("external_id") or ""),
                "is_new": bool(row.get("is_new")),
                "first_seen_at": str(row.get("first_seen_at") or ""),
                "last_seen_at": str(row.get("last_seen_at") or ""),
                "seen_label": str(row.get("seen_label") or ""),
                "feedback_status": str(row.get("feedback_status") or ""),
                "feedback_note": str(row.get("feedback_note") or ""),
                "source_link": str(row.get("source_link") or url),
                "display_url": str(row.get("display_url") or url),
                "site_name": str(row.get("site_name") or ""),
                "site_label": str(row.get("site_label") or row.get("site_name") or ""),
                "site_tier": str(row.get("site_tier") or "unknown"),
                "is_trusted": bool(row.get("is_trusted")),
                "published_at": str(row.get("published_at") or ""),
                "fetched_at": str(row.get("fetched_at") or ""),
                "relevance_score": row.get("relevance_score", 0),
                "source": str(row.get("source") or ""),
                "is_demo": str(row.get("source") or "") == "demo",
                "match_score": match.get("score"),
                "match_verdict": str(match.get("verdict") or ""),
                "match_verdict_label": str(match.get("verdict_label") or ""),
                "match_reasons": list(match.get("reasons") or []),
                "match_dimensions": dict(match.get("dimensions") or {}),
                "hard_blocked": bool(match.get("hard_blocked")),
                "matched_skills": list(match.get("matched_skills") or []),
                "missing_skills": list(match.get("missing_skills") or []),
                "fit_status": str(fit.get("status") or ""),
                "fit_label": str(fit.get("label") or ""),
                "fit_summary": str(fit.get("summary") or ""),
                "fit_requirements": list(fit.get("requirements") or []),
                "fit_actions": list(fit.get("actions") or []),
                "fit_can_generate": bool(fit.get("can_generate", True)),
            })
        return cards

    def analyze_projects(self, urls: list[str] | None = None) -> list[dict]:
        """解读用户给出的项目地址，生成客观项目画像。单个失败不影响其他项目。"""
        values = [str(value).strip() for value in (urls or []) if str(value).strip()]

        def analyze_one(value: str) -> tuple[str, dict | None, str]:
            try:
                snapshot = fetch_project(value, self.settings)
                return value, analyze_project(snapshot, self.llm, self.settings), ""
            except Exception as exc:  # noqa: BLE001 - 单项目失败不中断整体
                return value, None, f"{value}：{exc}"

        if len(values) > 1:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=min(4, len(values))) as pool:
                analyzed = list(pool.map(analyze_one, values))
        else:
            analyzed = [analyze_one(value) for value in values]

        profiles = [profile for _value, profile, _error in analyzed if profile is not None]
        errors = [error for _value, _profile, error in analyzed if error]
        self.last_projects = profiles
        self.last_project_errors = errors
        self.last_warnings = [f"项目解析失败：{error}" for error in errors]
        return profiles

    def load_template(self, path: str | None = None,
                      template_id: str = "") -> dict | None:
        """解析简历模板：优先内置模板，其次用户上传的文件。"""
        preset = builtin_template_path(template_id) if template_id else None
        custom = None
        if template_id and preset is None:
            custom = resolve_user_template(store_dir(self.settings), template_id)
            if custom is None:
                raise ValueError(f"模板不存在或已删除：{template_id}")
        target = preset or custom or (Path(path) if path else None)
        if target is None:
            self.last_template = None
            return None
        # 内置模板结构固定，不调用模型，既省一次调用也避免结构被改写
        profile = parse_template(target, self.settings, None if preset else self.llm)
        layout = (
            builtin_template_layout(template_id)
            if preset is not None
            else dict(DEFAULT_LAYOUT)
        )
        self.last_template = {
            "id": template_id,
            "source_name": profile.source_name,
            "suffix": profile.suffix,
            "sections": profile.sections,
            "field_labels": profile.field_labels,
            "style_notes": profile.style_notes,
            "raw_outline": profile.raw_outline,
            "warnings": profile.warnings,
            "context": profile.to_context(),
            "layout": layout,
        }
        self.last_warnings.extend(f"模板：{warning}" for warning in profile.warnings)
        return self.last_template

    def prepare_generation(self, indexes: list[int] | None = None,
                           urls: list[str] | None = None,
                           profile_fields: dict | None = None) -> dict:
        """生成前准备：为缺描述的实习列出候选工作项，供用户勾选确认。"""
        rows = self._select_rows(indexes, urls)
        if not rows:
            rows = self.last_results[:1]
        jd = self._light_jd(rows[0]) if rows else {}
        fields = profile_fields or {}
        profile_text = profile_fields_to_text(fields)
        experiences = []
        for index, exp in enumerate(fields.get("experience") or []):
            if not isinstance(exp, dict):
                continue
            company = str(exp.get("company") or "").strip()
            role = str(exp.get("role") or "").strip()
            description = str(exp.get("description") or "").strip()
            candidates: list[dict] = []
            if len(description) < 6 and (company or role):
                key = (company, role, str(jd.get("title") or ""))
                if key not in self._scaffold_cache:
                    self._scaffold_cache[key] = scaffold_experience(
                        company, role, jd, profile_text, self.llm
                    )
                candidates = self._scaffold_cache[key]
            experiences.append({
                "index": index,
                "company": company,
                "role": role,
                "period": str(exp.get("period") or "").strip(),
                "description": description,
                "candidates": candidates,
            })
        projects = [
            {
                "index": index,
                "name": str(profile.get("name") or ""),
                "code_points": list(profile.get("code_points") or []),
            }
            for index, profile in enumerate(self.last_projects)
            if profile.get("code_points")
        ]
        return {"experiences": experiences, "projects": projects}

    def prepare_questions(self, profile_text: str, job: dict | None = None,
                          answers: dict | None = None,
                          profile_fields: dict | None = None,
                          attribution: dict | None = None) -> list[dict]:
        """生成必须由用户本人回答的问题；已回答的不再问。

        传入 profile_fields 时启用结构化精确缺字段判断；
        传入 attribution（内容确认弹窗结果）时，已确认归属的项目贡献
        与已描述过的经历不再重复追问。
        """
        self.last_answers = answers or {}
        if self.settings.demo_mode:
            self.last_questions = []
            return self.last_questions
        template = self.last_template or {}
        self.last_questions = build_questions(
            profile_text=profile_text,
            job=job or (self.last_jds[0] if self.last_jds else {}),
            projects=self.last_projects,
            template_fields=template.get("field_labels", []),
            template_text=template.get("raw_outline", ""),
            llm=self.llm,
            answers=self.last_answers,
            settings=self.settings,
            profile_fields=profile_fields,
            attribution=attribution,
        )
        return self.last_questions

    def analyze_jds(self, top_n: int | None = None) -> list[dict]:
        """对搜索结果前 N 条解析 JD；抓不到正文时用标题+摘要兜底。"""
        if not self.last_results:
            raise ValueError("请先执行搜索")
        count = min(top_n or self.settings.top_jobs_for_resume, len(self.last_results))
        if self.settings.demo_mode:
            self.last_jds = demo_jds(count)
            return self.last_jds
        jds = []
        for row in self.last_results[:count]:
            try:
                jds.append(jd_from_row(row, self.llm, self.settings))
            except Exception as exc:  # noqa: BLE001 - 单条失败不影响其他岗位
                self.last_warnings.append(
                    f"JD 解析失败：{row.get('title') or row.get('url') or '未知岗位'}：{exc}"
                )
                continue
        self.last_jds = jds
        return jds

    # ---------- 匹配评分与按需生成 ----------
    def _enrich_profile(self, profile_text: str) -> str:
        """把项目、回答、确认亮点与归属说明并入匹配素材。"""
        enriched = profile_text
        if self.last_projects:
            enriched += "\n" + "\n".join(
                project_profile_to_text(profile) for profile in self.last_projects
            )
        if self.last_answers:
            from career_copilot.clarify import answers_to_text

            enriched += "\n" + answers_to_text(self.last_answers)
        if self.last_confirmed_highlights:
            enriched += "\n" + highlights_to_text(self.last_confirmed_highlights)
        if self.last_attribution:
            from career_copilot.highlights import attribution_to_text

            enriched += "\n" + attribution_to_text(self.last_attribution)
        return enriched

    def _match_prefs(self, profile_fields: dict | None) -> dict:
        """从档案里的求职意向提取匹配偏好；硬条件只在明确表达时启用。"""
        request = self.last_request or {}
        fields = profile_fields or {}
        city = str(
            request.get("filter_city") or request.get("city")
            or fields.get("intended_city") or ""
        ).strip()
        salary = str(
            request.get("filter_salary") or fields.get("intended_salary") or ""
        ).strip()
        hint = " ".join(
            str(item)
            for item in (
                request.get("query"),
                request.get("filter_role"),
                request.get("filter_city"),
                request.get("filter_salary"),
                fields.get("intended_role"),
                fields.get("intended_city"),
                fields.get("intended_salary"),
            )
            if str(item or "").strip()
        )
        hard = detect_hard_filters(hint)
        return {
            "city": city,
            "salary": salary,
            "degree": best_degree(profile_fields),
            "years": years_from_periods((profile_fields or {}).get("experience")),
            "hard_city": hard and bool(city),
            "hard_salary": hard and bool(salary),
        }

    def _score_jd(self, jd: dict, profile_text: str) -> dict:
        info = score_match(
            jd, profile_text, project_profiles=self.last_projects, prefs=self.last_prefs
        )
        info["url"] = str(jd.get("url") or "")
        info["job_title"] = str(jd.get("title") or "")
        info["job_company"] = str(jd.get("company") or "")
        info["fit"] = assess_fit(info, jd)
        return info

    def _demo_prefs(self, profile_fields: dict | None = None) -> dict:
        """演示模式的匹配偏好：固定演示候选人，忽略用户填的城市/薪资。"""
        fields = profile_fields or {}
        return {
            "city": "",
            "salary": "",
            "degree": best_degree(fields) or "本科",
            "years": 0,
            "hard_city": False,
            "hard_salary": False,
        }

    def _apply_demo_identity(self, profile_fields: dict | None = None) -> None:
        """演示模式只采用表单里的姓名/联系方式/意向，不采用会改变评分的城市与技能。"""
        fields = profile_fields or {}
        self.last_name = str(fields.get("name") or "").strip() or DEMO_NAME
        contact = {
            key: str(fields.get(key) or "").strip()
            for key in ("phone", "email", "wechat", "homepage")
            if str(fields.get(key) or "").strip()
        }
        self.last_contact = contact or dict(DEMO_CONTACT)
        self.last_intent = self._profile_intent(fields) or {
            "intended_role": "AI 应用开发实习生",
            "intended_city": "上海",
            "availability": "每周 4 天，可实习 6 个月",
        }

    def _demo_packages(self, jds: list[dict], profile_fields: dict | None = None) -> list[dict]:
        """演示模式：固定虚构简历，完全跳过模型调用。"""
        self._apply_demo_identity(profile_fields)
        self.last_matches = [self._score_jd(jd, self.last_match_profile) for jd in jds]
        self.last_resumes = []
        for index, jd in enumerate(jds):
            resume = build_demo_resume(jd)
            self.last_resumes.append({
                "index": index,
                "jd": jd,
                "match": self.last_matches[index],
                "resume": resume,
                "name": self.last_name,
                "contact": dict(self.last_contact),
                "layout": dict(resume.get("layout") or {}),
                "intent": dict(self.last_intent),
                "kind": "demo",
            })
        self.last_target_index = 0
        self.last_generation_kind = "demo"
        return self.last_resumes

    def _demo_build(self, profile_text: str, top_n: int | None = None,
                    profile_fields: dict | None = None) -> list[dict]:
        if not self.last_results:
            self.search({"query": "AI 应用开发 实习", "category": "jobs", "limit": 3})
        # 演示岗位和演示候选人是固定数据。用户填表只影响姓名、联系方式和求职意向，
        # 不能让缺少“技能”行的表单文本覆盖 DEMO_PROFILE，否则所有岗位都会掉到 9 分。
        self.last_profile = self.last_match_profile = self._enrich_profile(DEMO_PROFILE)
        self.last_prefs = self._demo_prefs(profile_fields)
        count = min(top_n or self.settings.top_jobs_for_resume, len(self.last_results))
        self.last_jds = demo_jds(count)
        return self._demo_packages(self.last_jds, profile_fields)

    def _merge_match(self, match: dict) -> None:
        url = str(match.get("url") or "")
        self.last_matches = [
            item for item in self.last_matches if str(item.get("url") or "") != url
        ]
        self.last_matches.append(match)
        self.last_matches.sort(key=lambda item: item.get("score", 0), reverse=True)

    def _match_for_url(self, jd: dict) -> dict:
        url = str(jd.get("url") or "")
        for match in self.last_matches:
            if str(match.get("url") or "") == url:
                return match
        return self._score_jd(jd, self.last_profile)

    def _light_jd(self, row: dict) -> dict:
        """只用标题/摘要做规则画像，不联网、不调模型。"""
        return jd_from_row(row, None, self.settings, fetch=False)

    def _full_jd(self, row: dict) -> dict:
        """用户选定岗位后抓正文做完整解析，并按 URL 缓存避免重复消耗。"""
        if self.settings.demo_mode:
            for jd in demo_jds(3):
                if jd.get("title") == row.get("title"):
                    return jd
            return demo_jds(1)[0]
        url = str(row.get("url") or "")
        cached = self._jd_cache.get(url)
        if cached is not None:
            return cached
        try:
            jd = jd_from_row(row, self.llm, self.settings)
        except Exception as exc:  # noqa: BLE001 - 单条失败不中断整体
            self.last_warnings.append(
                f"JD 解析失败：{row.get('title') or url or '未知岗位'}：{exc}"
            )
            jd = self._light_jd(row)
        self._jd_cache[url] = jd
        return jd

    @staticmethod
    def _dedupe_rows(rows: list[dict]) -> list[dict]:
        seen: set[str] = set()
        result: list[dict] = []
        for row in rows:
            url = str(row.get("url") or "")
            if url and url in seen:
                continue
            if url:
                seen.add(url)
            result.append(row)
        return result

    def _select_rows(self, indexes: list[int] | None,
                     urls: list[str] | None) -> list[dict]:
        selected: list[dict] = []
        wanted = {str(url).strip() for url in urls or [] if str(url).strip()}
        if wanted:
            selected = [
                row for row in self.last_results
                if str(row.get("url") or "") in wanted
            ]
        if not selected and indexes:
            for value in indexes:
                try:
                    index = int(value)
                except (TypeError, ValueError):
                    continue
                if 1 <= index <= len(self.last_results):
                    selected.append(self.last_results[index - 1])
        return self._dedupe_rows(selected)

    def _load_knowledge(self) -> tuple[dict, dict]:
        knowledge = load_resume_knowledge()
        for warning in knowledge.get("warnings", []):
            text = f"简历知识库：{warning}"
            if text not in self.last_warnings:
                self.last_warnings.append(text)
        rule_library = load_rule_library()
        for warning in rule_library.get("warnings", []):
            text = f"包装规则库：{warning}"
            if text not in self.last_warnings:
                self.last_warnings.append(text)
        return knowledge, rule_library

    def _mine_highlights(self, primary_jd: dict, profile_text: str,
                         profile_fields: dict | None, knowledge: dict,
                         rule_library: dict, attribution: dict | None) -> list[dict]:
        experiences = (profile_fields or {}).get("experience")
        highlight_knowledge = dict(knowledge)
        highlight_knowledge["packaging"] = (
            rules_to_text(select_rules(
                rule_library,
                build_rule_context(primary_jd, profile_text, profile_fields),
            ))
            or knowledge.get("packaging", "")
        )
        return mine_highlights(
            self.last_projects, primary_jd, profile_text, self.last_answers, self.llm,
            experiences=experiences, attribution=attribution,
            knowledge=highlight_knowledge,
        )

    def build_resumes(self, profile_text: str, top_n: int | None = None,
                      confirmed_highlights: list[dict] | None = None,
                      profile_fields: dict | None = None,
                      attribution: dict | None = None,
                      extra_notes: str = "",
                      zero_experience: dict | None = None) -> list[dict]:
        """对用户背景与每个目标岗位做匹配并生成简历。

        保留为「一键完整链路」的兼容入口；新的 Web 流程先 search_only，
        用户选定岗位后再调用 generate_resumes，避免无条件生成多份简历。
        """
        if self.settings.demo_mode:
            return self._demo_build(profile_text, top_n, profile_fields)
        profile_text = (profile_text or "").strip()
        if not profile_text:
            raise ValueError("用户背景不能为空")
        if not self.last_jds:
            self.analyze_jds(top_n)

        self._apply_profile_identity(profile_fields)
        self.last_intent = self._profile_intent(profile_fields)
        confirmed_highlights = confirmed_highlights or []
        self.last_confirmed_highlights = confirmed_highlights
        self.last_attribution = attribution
        knowledge, rule_library = self._load_knowledge()

        primary_jd = self.last_jds[0] if self.last_jds else {}
        self.last_proposed_highlights = self._mine_highlights(
            primary_jd, profile_text, profile_fields, knowledge, rule_library, attribution
        )
        self._highlight_source_url = str(primary_jd.get("url") or "")

        self.last_profile = self._enrich_profile(profile_text)
        self.last_match_profile = self.last_profile
        self.last_prefs = self._match_prefs(profile_fields)
        self.last_matches = sorted(
            (self._score_jd(jd, self.last_profile) for jd in self.last_jds),
            key=lambda item: item.get("score", 0), reverse=True,
        )
        template = self.last_template or {}
        self.last_resumes = []
        for index, jd in enumerate(
            self.last_jds[:top_n or self.settings.top_jobs_for_resume]
        ):
            match = self._match_for_url(jd)
            resume = generate_resume(
                profile_text, jd, match, self.llm,
                project_profiles=self.last_projects,
                template_context=template.get("context", ""),
                answers=self.last_answers,
                highlights=confirmed_highlights,
                knowledge=knowledge,
                profile_fields=profile_fields,
                attribution=attribution,
                extra_notes=extra_notes,
                zero_experience=zero_experience,
            )
            self.last_warnings.extend(
                f"简历「{jd.get('title') or '目标岗位'}」：{warning}"
                for warning in resume.get("warnings", [])
            )
            self.last_resumes.append({
                "index": index,
                "jd": jd,
                "match": match,
                "resume": resume,
                "name": self.last_name,
                "contact": dict(self.last_contact),
                "layout": dict(
                    (self.last_template or {}).get("layout")
                    or resume.get("layout") or {}
                ),
                "intent": dict(self.last_intent),
                "kind": "targeted",
            })
        self.last_target_index = 0
        self.last_generation_kind = "targeted"
        return self.last_resumes

    def search_only(self, request: dict, profile_text: str,
                    profile_fields: dict | None = None,
                    answers: dict | None = None,
                    confirmed_highlights: list[dict] | None = None,
                    attribution: dict | None = None,
                    project_urls: list[str] | None = None) -> list[dict]:
        """只搜索 + 轻量匹配，不解析完整 JD、不挖亮点、不生成简历。"""
        profile_text = (profile_text or "").strip()
        if project_urls and list(project_urls) != self._project_urls:
            self.analyze_projects(project_urls)
            self._project_urls = list(project_urls)
        self.last_answers = answers or {}
        self.last_confirmed_highlights = confirmed_highlights or []
        self.last_attribution = attribution
        self.last_resumes = []
        self.last_jds = []
        self.last_light_jds = []
        self.last_proposed_highlights = []
        self._highlight_source_url = ""
        self._jd_cache = {}

        self.search(request)
        if self.settings.demo_mode:
            # 演示模式搜索阶段也用固定候选人画像，否则用户填了城市/岗位后，
            # 卡片会按表单文本打出 45 分，和生成阶段的 77/66/63 对不上。
            self.last_profile = self.last_match_profile = self._enrich_profile(DEMO_PROFILE)
            self.last_prefs = self._demo_prefs(profile_fields)
            self._apply_demo_identity(profile_fields)
        else:
            self.last_match_profile = self._enrich_profile(profile_text)
            self.last_prefs = self._match_prefs(profile_fields)
        matches: list[dict] = []
        for row in self.last_results:
            # 演示岗位的完整技能写在 demo_data 里，搜索卡片直接用它评分，
            # 才能和生成阶段（同样使用完整演示 JD）得到一致分数。
            jd = self._full_jd(row) if self.settings.demo_mode else self._light_jd(row)
            self.last_light_jds.append(jd)
            matches.append(self._score_jd(jd, self.last_match_profile))
        min_score = max(0, min(100, int(request.get("min_match_score") or 0)))
        if min_score:
            paired = list(zip(self.last_results, self.last_light_jds, matches))
            kept = [
                item for item in paired
                if float(item[2].get("score") or 0) >= min_score
            ]
            if not kept:
                raise ValueError(
                    f"没有岗位达到最低匹配分 {min_score}。"
                    "可降低门槛、补充个人背景或更换关键词后再试。"
                )
            self.last_results = [item[0] for item in kept]
            self.last_light_jds = [item[1] for item in kept]
            matches = [item[2] for item in kept]
        self.last_matches = sorted(
            matches, key=lambda item: item.get("score", 0), reverse=True
        )
        return self.last_results

    def generate_resumes(self, *args, **kwargs) -> list[dict]:
        """带 trace 的简历生成入口；真实逻辑在同文件的 impl 方法。"""
        run_id = ""
        started = time.perf_counter()
        if self.trace is not None:
            try:
                run_id = self.trace.start_run("generate_resumes", f"mode={kwargs.get('mode', 'targeted')}")
                self._trace_run_id = run_id
            except Exception:
                run_id = ""
        try:
            result = self._generate_resumes_impl(*args, **kwargs)
            if run_id and self.trace is not None:
                tokens_in = sum(
                    int((item.get("resume") or {}).get("prompt_tokens") or 0)
                    for item in result
                )
                tokens_out = sum(
                    int((item.get("resume") or {}).get("completion_tokens") or 0)
                    for item in result
                )
                self.trace.finish_run(
                    run_id, status="ok",
                    output_summary=f"{len(result)} resumes in {(time.perf_counter() - started):.3f}s",
                    tokens_in=tokens_in, tokens_out=tokens_out,
                )
            return result
        except Exception as exc:
            if run_id and self.trace is not None:
                try:
                    self.trace.finish_run(run_id, status="error", error=str(exc))
                except Exception:
                    pass
            raise

    def _generate_resumes_impl(self, profile_text: str, indexes: list[int] | None = None,
                         urls: list[str] | None = None, mode: str = "targeted",
                         profile_fields: dict | None = None,
                         answers: dict | None = None, template_path: str = "",
                         confirmed_highlights: list[dict] | None = None,
                         attribution: dict | None = None,
                         project_urls: list[str] | None = None,
                         template_id: str = "",
                         extra_notes: str = "",
                         zero_experience: dict | None = None,
                         force: bool = False,
                         imported_jds: list[dict] | None = None) -> list[dict]:
        """只对用户选中的岗位生成简历。

        mode=targeted：每个选中岗位生成一份定向简历（通常 1 个）；
        mode=base：用选中 3-5 个岗位的加权共性，生成一份岗位族主简历底稿。
        imported_jds：用户手动粘贴的 JD，可直接参与生成，不要求先搜索。
        """
        if self.settings.demo_mode:
            with self._span("demo_generate"):
                return self._demo_build(
                    profile_text, len(imported_jds or []) or None, profile_fields
                )
        extra_jds = [dict(jd) for jd in (imported_jds or []) if jd.get("title")]
        if not self.last_results and not extra_jds:
            raise ValueError("请先搜索岗位，或先导入一份 JD")
        rows = self._select_rows(indexes, urls)
        if not rows and not extra_jds:
            raise ValueError("请先选择要生成简历的岗位")
        if mode not in {"targeted", "base"}:
            raise ValueError(f"不支持的生成方式：{mode}")
        if mode == "base":
            if len(rows) + len(extra_jds) < 2:
                raise ValueError("通用底稿至少选择 2 个岗位（建议 3-5 个）")
            rows = rows[:5]
        if project_urls and list(project_urls) != self._project_urls:
            self.analyze_projects(project_urls)
            self._project_urls = list(project_urls)

        profile_text = (profile_text or "").strip()
        if not profile_text:
            raise ValueError("用户背景不能为空")
        self._apply_profile_identity(profile_fields)
        self.last_intent = self._profile_intent(profile_fields)
        self.last_answers = answers or {}
        self.last_confirmed_highlights = confirmed_highlights or []
        self.last_attribution = attribution
        if template_id or template_path:
            marker = template_id or Path(template_path).name
            if not self.last_template or (
                self.last_template.get("id") or self.last_template.get("source_name")
            ) != marker:
                self.load_template(template_path, template_id)
        else:
            # 用户选择「不使用模板」时清掉上一次的模板上下文
            self.last_template = None

        self.last_profile = self._enrich_profile(profile_text)
        self.last_match_profile = self.last_profile
        self.last_prefs = self._match_prefs(profile_fields)
        knowledge, rule_library = self._load_knowledge()

        jds = [self._full_jd(row) for row in rows]
        for jd in extra_jds:
            jd.setdefault("source", "imported")
            if not jd.get("url"):
                jd["url"] = f"imported:{jd.get('id') or len(jds) + 1}"
            jds.append(jd)
        self.last_jds = jds
        for jd in jds:
            self._merge_match(self._score_jd(jd, self.last_profile))

        primary_jd = jds[0]
        primary_url = str(primary_jd.get("url") or "")
        if not self.last_confirmed_highlights and (
            not self.last_proposed_highlights
            or self._highlight_source_url != primary_url
        ):
            self.last_proposed_highlights = self._mine_highlights(
                primary_jd, profile_text, profile_fields,
                knowledge, rule_library, attribution,
            )
            self._highlight_source_url = primary_url

        template = self.last_template or {}
        targets: list[tuple[dict, dict, str]] = []
        if mode == "base":
            family = build_family_jd(jds)
            match = self._score_jd(family, self.last_profile)
            self._merge_match(match)
            targets.append((family, match, "base"))
        else:
            targets = [(jd, self._match_for_url(jd), "targeted") for jd in jds]

        blocked = []
        for target_jd, target_match, _kind in targets:
            gate = target_match.get("fit") or assess_fit(target_match, target_jd)
            allowed, reason = gate_allows(gate, force=force)
            if not allowed:
                blocked.append(reason)
        if blocked:
            raise ValueError(blocked[0])

        self.last_resumes = []
        for index, (jd, match, kind) in enumerate(targets):
            with self._span("generate_resume"):
                resume = generate_resume(
                    profile_text, jd, match, self.llm,
                    project_profiles=self.last_projects,
                    template_context=template.get("context", ""),
                    answers=self.last_answers,
                    highlights=self.last_confirmed_highlights,
                    knowledge=knowledge,
                    profile_fields=profile_fields,
                    attribution=self.last_attribution,
                    extra_notes=extra_notes,
                    zero_experience=zero_experience,
                )
            self.last_warnings.extend(
                f"简历「{jd.get('title') or '目标岗位'}」：{warning}"
                for warning in resume.get("warnings", [])
            )
            self.last_resumes.append({
                "index": index,
                "jd": jd,
                "match": match,
                "resume": resume,
                "name": self.last_name,
                "contact": dict(self.last_contact),
                "layout": dict(
                    (self.last_template or {}).get("layout")
                    or resume.get("layout") or {}
                ),
                "intent": dict(self.last_intent),
                "kind": kind,
            })
        self.last_target_index = 0
        self.last_generation_kind = mode
        return self.last_resumes

    def run(self, request: dict, profile_text: str) -> dict:
        """一键执行完整链路。"""
        self.search(request)
        self.analyze_jds()
        packages = self.build_resumes(profile_text)
        return {
            "query": self.last_query,
            "mode": self.last_mode,
            "jobs": self.last_results,
            "jds": self.last_jds,
            "matches": self.last_matches,
            "resumes": packages,
        }

    def export_all(self) -> dict[str, str]:
        """导出全部产物，返回 格式->相对文件名。"""
        if not self.last_results and not self.last_resumes:
            raise ValueError("没有可导出的搜索结果")

        result: dict[str, str] = {}
        # 手动导入 JD 时没有搜索结果，只导出简历产物
        if self.last_results:
            for fmt, filename in (("csv", "results.csv"), ("json", "results.json"),
                                  ("md", "report.md"), ("xlsx", "analysis.xlsx")):
                write_report(self._output_path(filename), fmt, self.last_results,
                             self.last_query, self.last_category)
                result[f"report_{fmt}"] = filename

        if self.last_resumes:
            primary = self.last_resumes[self.last_target_index or 0]
            jd = primary["jd"]
            resume = primary["resume"]
            for fmt, filename in (("md", "resume.md"), ("json", "resume.json"),
                                  ("docx", "resume.docx"), ("pdf", "resume.pdf")):
                target = self._output_path(filename)
                if fmt == "docx" and (self.last_template or {}).get("suffix") == ".docx":
                    template_id = str((self.last_template or {}).get("id") or "")
                    template_path = resolve_user_template(
                        store_dir(self.settings), template_id
                    ) if template_id else None
                    if template_path:
                        filled, reason = fill_docx_template(
                            template_path, target, resume, jd,
                            name=self.last_name, contact=self.last_contact,
                            intent=self.last_intent,
                        )
                        if filled:
                            result[f"resume_{fmt}"] = filename
                            continue
                        if reason not in {"模板没有 Jinja 占位符", "未安装 docxtpl"}:
                            self.last_warnings.append(f"模板填充失败，已回退默认版式：{reason}")
                write_resume(target, fmt, resume, jd,
                             name=self.last_name, profile_text=self.last_profile,
                             contact=self.last_contact,
                             layout=(
                                 (self.last_template or {}).get("layout")
                                 or resume.get("layout")
                             ),
                             intent=self.last_intent)
                result[f"resume_{fmt}"] = filename
        return result

    def files(self) -> list[dict]:
        """列出当前会话已生成的下载文件。"""
        root = self.settings.output_path(self.output_dir)
        if not root.is_dir():
            return []
        return [
            {"name": path.name, "size": path.stat().st_size}
            for path in sorted(root.iterdir()) if path.is_file()
        ]


__all__ = ["CareerService"]
