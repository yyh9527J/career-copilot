"""LangGraph 条件分支测试：低适配岗位提前终止。"""

from __future__ import annotations

from langgraph.checkpoint.memory import MemorySaver

from career_copilot.graph import build_graph, run_pipeline


class _BlockedService:
    def __init__(self):
        self.llm = None
        self.last_matches = [
            {"fit": {"can_generate": False, "label": "不建议投", "score": 20},
             "score": 20},
            {"fit": {"can_generate": False, "label": "不建议投", "score": 18},
             "score": 18},
        ]
        self.last_warnings = []
        self.last_projects = []
        self.last_template = None
        self.last_answers = {}
        self.last_proposed_highlights = []
        self.last_confirmed_highlights = []
        self.called_build = False

    def analyze_projects(self, urls):
        return []

    def load_template(self, path, template_id=""):
        return {}

    def search(self, request):
        return [{"title": "低适配岗位"}], "demo"

    def analyze_jds(self, top_n=None):
        return [{"title": "低适配岗位", "skills": []}]

    def build_resumes(self, *args, **kwargs):
        self.called_build = True
        return []

    def prepare_questions(self, *args, **kwargs):
        return []

    def export_all(self):
        return {}


def test_pipeline_stops_when_all_jobs_are_blocked():
    service = _BlockedService()
    graph = build_graph(service=service, llm=None)
    result = run_pipeline(
        graph,
        user_input="测试",
        profile_text="Python 后端",
        confirmed_request={"query": "测试"},
        enforce_fit=True,
    )
    assert result["stage"] == "blocked"
    assert result["fit_blocked"] is True
    assert service.called_build is False


def test_pipeline_passes_gate_when_enforce_fit_disabled():
    service = _BlockedService()
    graph = build_graph(service=service, llm=None)
    result = run_pipeline(
        graph,
        user_input="测试",
        profile_text="Python 后端",
        confirmed_request={"query": "测试"},
        enforce_fit=False,
    )
    assert result["stage"] == "done"
    assert service.called_build is True


def test_graph_can_pause_and_resume_before_generation():
    service = _BlockedService()
    graph = build_graph(
        service=service,
        llm=None,
        checkpointer=MemorySaver(),
        interrupt_before=["match_and_write"],
    )
    config = {"configurable": {"thread_id": "p1-test"}}
    state = {
        "user_input": "测试",
        "profile_text": "Python 后端",
        "confirmed_request": {"query": "测试"},
        "profile_fields": {},
        "project_urls": [],
        "template_path": "",
        "template_id": "",
        "answers": {},
        "confirmed_highlights": [],
        "attribution": {},
        "enforce_fit": False,
        "force": False,
        "messages": [],
    }
    paused = graph.invoke(state, config=config)
    assert service.called_build is False
    assert paused["stage"] == "fit_checked"

    resumed = graph.invoke(None, config=config)
    assert service.called_build is True
    assert resumed["stage"] == "done"
