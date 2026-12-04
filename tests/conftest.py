"""测试公共夹具：全部离线，依赖 demo 数据源与 FakeLLM。"""

from __future__ import annotations

import pytest

from career_copilot.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        deepseek_api_key="test-key",
        search_workspace_root=str(tmp_path),
        search_source="demo",
        search_db_path="data/test.db",
        search_default_limit=3,
        search_max_limit=30,
        top_jobs_for_resume=2,
    )


class FakeLLM:
    """按调用顺序返回响应，支持 JSON 解析链路测试。"""

    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return next(self.responses)


@pytest.fixture
def sample_rows():
    return [
        {
            "source": "demo", "external_id": "a1", "category": "jobs",
            "query": "Java 后端", "title": "Java 后端开发工程师（校招）",
            "url": "https://jobs.example.com/1", "site_name": "招聘站",
            "snippet": "岗位职责：负责后端服务开发。任职要求：Java、Spring Boot、SQL、Redis。本科及以上学历。",
            "summary": "", "published_at": "2026-11-30", "fetched_at": "2026-12-01",
        },
        {
            "source": "demo", "external_id": "b2", "category": "jobs",
            "query": "Java 后端", "title": "Python 数据分析实习生",
            "url": "https://jobs.example.com/2", "site_name": "招聘站",
            "snippet": "职责：数据清洗与分析。要求：Python、SQL、pandas。",
            "summary": "", "published_at": "2026-11-28", "fetched_at": "2026-12-01",
        },
    ]


@pytest.fixture
def profile_text():
    return (
        "张三，本科，计算机专业，2026 届。\n"
        "掌握 Java、Python、SQL、Redis、Git。\n"
        "项目：校园二手书平台，后端开发，使用 Java 和 Spring Boot，"
        "实现了图书检索与订单管理，服务 200 名同学。\n"
        "实习：某科技公司后端实习生，参与订单系统开发。"
    )
