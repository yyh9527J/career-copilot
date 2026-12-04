"""正规站点偏好 + 关键词确认 + 岗位卡片链接：全部离线，不联网。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from career_copilot.exporters import RESULT_COLUMNS, write_report
from career_copilot.graph import build_graph, run_pipeline
from career_copilot.intent import (
    confirm_keywords,
    looks_like_keywords,
    prepare_keywords,
)
from career_copilot.ranking import rank_results
from career_copilot.service import CareerService
from career_copilot.sources import demo_results
from career_copilot.trusted_sites import (
    all_trusted_sites,
    annotate_results,
    site_info,
    trusted_queries,
    valid_url,
)
from web.main import create_app

# ---------- 站点识别与链接 ----------

def test_whitelist_covers_user_named_sites():
    names = {item["name"] for item in all_trusted_sites()}
    assert {"BOSS直聘", "智联招聘", "牛客网", "实习僧"} <= names


def test_site_info_classifies_sources():
    assert site_info("https://www.zhipin.com/job/123")["is_trusted"] is True
    assert site_info("https://sou.zhaopin.com/?kw=java")["site_label"] == "智联招聘"
    assert site_info("https://www.nowcoder.com/jobs/1")["site_tier"] == "trusted"
    assert site_info("https://wenku.baidu.com/view/1")["site_tier"] == "low_quality"
    assert site_info("https://example.org/post/1")["site_tier"] == "unknown"
    assert site_info("https://m.zhipin.com/job/1")["site_domain"] == "zhipin.com"


def test_valid_url_rejects_unsafe_schemes():
    assert valid_url("https://www.zhipin.com/a") is True
    assert valid_url("javascript:alert(1)") is False
    assert valid_url("") is False
    assert valid_url("ftp://example.com/a") is False


def test_annotate_results_keeps_only_clickable_links():
    rows = [
        {"url": "javascript:alert(1)", "title": "注入", "site_name": "x"},
        {"url": "", "title": "无链接"},
        {"url": "https://www.zhipin.com/job/1", "title": "Java 后端", "site_name": "BOSS直聘"},
        {"url": "https://example.org/a", "title": "普通页", "site_name": "某站"},
    ]
    annotated = annotate_results(rows)
    assert len(annotated) == 2
    assert all(valid_url(row["source_link"]) for row in annotated)
    assert annotated[0]["is_trusted"] is True
    assert annotated[0]["display_url"] == "https://www.zhipin.com/job/1"
    assert annotated[1]["site_tier"] == "unknown"


def test_trusted_queries_add_site_variants():
    queries = trusted_queries("广州 Java 后端", 2)
    assert len(queries) == 2
    assert "BOSS直聘" in queries[0]
    assert all("广州 Java 后端" in query for query in queries)
    assert trusted_queries("Java", 0) == []


def test_rank_results_prefers_trusted_sites():
    rows = [
        {"source": "bocha", "title": "Java 后端工程师", "url": "https://example.org/post/2",
         "site_name": "某博客", "snippet": "Java 后端", "summary": "", "published_at": ""},
        {"source": "bocha", "title": "Java 后端工程师", "url": "https://www.zhipin.com/job/1",
         "site_name": "BOSS直聘", "snippet": "Java 后端", "summary": "", "published_at": ""},
        {"source": "bocha", "title": "Java 后端 简历模板下载", "url": "https://wenku.baidu.com/v/3",
         "site_name": "百度文库", "snippet": "模板", "summary": "", "published_at": ""},
    ]
    ranked, dropped = rank_results(rows, "Java 后端", "jobs")
    assert ranked[0]["url"] == "https://www.zhipin.com/job/1"
    assert dropped == 1                       # 文库/模板页被过滤
    assert ranked[0]["relevance_score"] > ranked[-1]["relevance_score"]


def test_demo_results_have_real_clickable_links():
    rows = demo_results("Java 后端", "jobs", 4)
    assert len(rows) == 4
    assert all(valid_url(row["url"]) for row in rows)
    assert all("离线演示" in row["title"] for row in rows)
    assert all(site_info(row["url"])["is_trusted"] for row in rows)


# ---------- 多搜索提供商与求职意向 ----------
def test_tavily_and_serper_adapters_normalize_results(settings, monkeypatch):
    from career_copilot import sources

    calls = []

    def fake_post(url, body, headers, _settings, label):
        calls.append((url, body, headers, label))
        if label == "Tavily":
            return {"results": [{"title": "Java 后端", "url": "https://example.org/java",
                                 "content": "Java 岗位", "published_date": "2026-12-01"}]}
        return {"organic": [{"title": "Java 后端", "link": "https://example.org/java",
                             "snippet": "Java 岗位", "date": "1 day ago"}]}

    monkeypatch.setattr(sources, "_post_search_json", fake_post)
    settings.tavily_api_key = "tavily-secret"
    settings.serper_api_key = "serper-secret"
    tavily = sources.tavily_search("Java", "jobs", 3, "oneWeek", settings)
    serper = sources.serper_search("Java", "jobs", 3, "oneMonth", settings)
    assert tavily[0]["source"] == "tavily" and tavily[0]["url"].startswith("https://")
    assert serper[0]["source"] == "serper" and serper[0]["snippet"] == "Java 岗位"
    assert calls[0][1]["time_range"] == "week"
    assert calls[1][1]["tbs"] == "qdr:m"
    assert "tavily-secret" not in str(tavily) and "serper-secret" not in str(serper)


def test_service_uses_explicitly_selected_search_provider(settings, monkeypatch):
    from career_copilot import service as service_module

    settings.search_provider = "tavily"
    settings.search_source = "demo"
    settings.tavily_api_key = "secret"
    settings.trusted_site_query_count = 0
    monkeypatch.setattr(service_module, "tavily_search", lambda query, category, limit, freshness, _settings: [{
        "source": "tavily", "external_id": "job-1", "category": category, "query": query,
        "title": "Java 后端工程师", "url": "https://example.org/job/1",
        "site_name": "Example", "snippet": "Java 后端", "summary": "", "published_at": "",
        "fetched_at": "2026-12-02 00:00:00", "raw_json": "{}",
    }])
    career = CareerService(settings)
    rows, mode = career.search({"query": "Java 后端", "limit": 1})
    assert rows[0]["source"] == "tavily"
    assert mode.startswith("tavily")


def test_confirm_keywords_excludes_salary_and_availability(settings):
    request = confirm_keywords("Java 后端", settings=settings, base_request={
        "filter_role": "后端", "filter_city": "广州",
        "filter_salary": "15-20K", "filter_availability": "随时到岗",
    })
    assert "广州" in request["query"]
    # 薪资/到岗时间属于简历信息，不并入搜索词
    assert "15-20K" not in request["query"]
    assert "随时到岗" not in request["query"]


# ---------- 关键词确认 ----------

def test_looks_like_keywords_distinguishes_direct_input():
    assert looks_like_keywords("广州 Java 后端 校招") is True
    assert looks_like_keywords("想找广州的 Java 后端校招岗位，最近一周发布的") is False
    assert looks_like_keywords("") is False


def test_prepare_keywords_direct_and_parsed(settings):
    direct = prepare_keywords("北京 Go 后端 实习", None, settings)
    assert direct["source"] == "direct"
    assert direct["keywords"] == "北京 Go 后端 实习"
    assert direct["tokens"]

    parsed = prepare_keywords("想找广州的 Java 后端校招岗位，近一周的", None, settings)
    assert parsed["source"] == "parsed"
    assert "Java" in parsed["keywords"]
    assert parsed["request"]["freshness"] == "oneWeek"


def test_confirm_keywords_preserves_user_edits(settings):
    request = confirm_keywords("上海 Python 算法 校招", "帮我找算法岗", settings,
                               {"limit": 7, "freshness": "oneMonth"})
    assert request["query"] == "上海 Python 算法 校招"
    assert request["city"] == "上海"
    assert request["limit"] == 7
    assert request["freshness"] == "oneMonth"


def test_keywords_endpoint_only_prepares_never_searches(settings):
    app = create_app(settings, llm=None)
    client = TestClient(app)
    response = client.post("/keywords", json={"description": "想找深圳的前端实习"})
    assert response.status_code == 200
    data = response.json()
    assert data["keywords"]
    assert data["source"] == "parsed"
    assert data["tokens"]
    assert len(data["trusted_sites"]) >= 4
    runtime = app.state.sessions.get(data["session_id"])
    assert runtime.service.last_results == []          # 确认前不联网、不搜索


def test_run_uses_confirmed_keywords_verbatim(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text",
                        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    client = TestClient(create_app(settings, llm=None))
    response = client.post("/run", json={
        "description": "想找北京的后端岗位",
        "keywords": "北京 Go 后端 校招",
        "profile": profile_text,
    })
    data = response.json()
    assert data["stage"] == "done"
    assert data["query"] == "北京 Go 后端 校招"
    assert data["keywords"] == "北京 Go 后端 校招"


def test_pipeline_confirmed_request_skips_parsing(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text",
                        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings, output_dir="exports/sessions/confirmed")
    graph = build_graph(settings, service, llm=None)
    confirmed = {"query": "杭州 数据分析 实习", "category": "jobs",
                 "limit": 2, "freshness": "noLimit", "city": "杭州"}
    state = run_pipeline(graph, "完全不同的描述", profile_text,
                         confirmed_request=confirmed)
    assert state["stage"] == "done"
    assert state["request"]["query"] == "杭州 数据分析 实习"
    assert service.last_query == "杭州 数据分析 实习"


# ---------- 岗位卡片与导出 ----------

def test_job_cards_carry_full_info_and_link(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text",
                        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    service = CareerService(settings)
    service.search({"query": "Java 后端", "category": "jobs", "limit": 3})
    service.analyze_jds()
    service.build_resumes(profile_text)
    cards = service.job_cards()
    assert len(cards) == 3
    for card in cards:
        assert valid_url(card["url"])
        assert card["source_link"] == card["url"]
        for key in ("title", "company", "city", "salary", "experience", "education",
                    "skills", "responsibilities", "requirements", "site_label",
                    "site_tier", "is_trusted", "is_demo"):
            assert key in card, key
    assert service.last_trusted_count == 3
    assert service.last_query_variants[0] == "Java 后端"


def test_run_returns_resumes_and_cards(settings, monkeypatch, profile_text):
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text",
                        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    data = TestClient(create_app(settings, llm=None)).post("/run", json={
        "description": "广州 Java 后端校招", "keywords": "广州 Java 后端 校招",
        "profile": profile_text,
    }).json()
    assert data["resumes"]                     # 之前误读 state["resumes"] 导致恒为空
    assert data["job_cards"]
    assert data["trusted_sites"]
    assert data["query_variants"]


def test_export_includes_link_columns_and_plain_url(tmp_path, sample_rows):
    rows = annotate_results(sample_rows)
    assert "source_link" in RESULT_COLUMNS and "site_tier" in RESULT_COLUMNS
    path = tmp_path / "report.md"
    write_report(path, "md", rows, "Java 后端")
    text = path.read_text(encoding="utf-8")
    assert "出处链接（可直接打开/复制）" in text
    assert "https://jobs.example.com/1" in text


def test_full_two_stage_flow_and_export_files(settings, monkeypatch, profile_text, tmp_path):
    """端到端：/keywords 只解读 → 用户修改关键词 → /run 搜索 → 导出文件含链接。"""
    import career_copilot.jd as jd_module

    monkeypatch.setattr(jd_module, "fetch_jd_text",
                        lambda *_a, **_k: (_ for _ in ()).throw(ValueError("offline")))
    app = create_app(settings, llm=None)
    client = TestClient(app)

    prepared = client.post("/keywords", json={
        "description": "想找广州的 Java 后端校招岗位，最近一周发布的"
    }).json()
    assert prepared["source"] == "parsed"
    assert app.state.sessions.get(prepared["session_id"]).service.last_results == []

    result = client.post("/run", json={
        "description": "想找广州的 Java 后端校招岗位，最近一周发布的",
        "keywords": "广州 Java 后端 校招",     # 用户编辑后的确认词
        "search_limit": 3,
        "profile": profile_text,
        "session_id": prepared["session_id"],
    }).json()
    assert result["stage"] == "done"
    assert result["query"] == "广州 Java 后端 校招"
    assert result["job_cards"]
    assert all(valid_url(card["url"]) for card in result["job_cards"])
    assert result["resumes"]
    assert result["query_variants"][0] == "广州 Java 后端 校招"

    out = settings.output_path(f"exports/sessions/{result['session_id']}")
    header = (out / "results.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    assert "source_link" in header and "site_tier" in header
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "出处链接（可直接打开/复制）" in report
    assert "https://" in report


def test_relative_workspace_root_is_normalized(tmp_path, monkeypatch):
    """SEARCH_WORKSPACE_ROOT 写成相对路径时仍应能创建会话目录。"""
    from career_copilot.config import Settings as BareSettings

    monkeypatch.chdir(tmp_path)
    local = BareSettings(_env_file=None, deepseek_api_key="k",
                         search_workspace_root=".", search_source="demo",
                         search_db_path="data/t.db", search_default_limit=2)
    assert local.root_path.is_absolute()
    response = TestClient(create_app(local, llm=None)).post(
        "/keywords", json={"description": "Java 后端"}
    )
    assert response.status_code == 200
    assert response.json()["keywords"]
