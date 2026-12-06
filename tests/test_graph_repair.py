"""LangGraph 审计 -> 修复循环测试。"""

from __future__ import annotations

from career_copilot.graph import build_graph, run_pipeline

GOOD_RESUME = {
    "summary": "计算机本科在读，目标 AI 应用开发实习生。",
    "skills": ["Python", "FastAPI"],
    "experience": [{
        "company": "某公司",
        "role": "后端实习生",
        "period": "2025.06-2025.12",
        "background": "内部检索接口。",
        "responsibilities": ["实现检索接口，把响应时间降低 20%。"],
        "outcomes": ["接口测试覆盖 18 个用例。"],
    }],
}


class _RepairService:
    def __init__(self, always_bad: bool = False):
        self.llm = None
        self.last_matches = []
        self.last_warnings = []
        self.last_projects = []
        self.last_template = None
        self.last_answers = {}
        self.last_proposed_highlights = []
        self.last_confirmed_highlights = []
        self.last_jds = [{"title": "AI 应用开发实习生", "skills": ["Python"]}]
        self.last_resumes = []
        self.repair_calls = 0
        self.always_bad = always_bad

    def analyze_projects(self, urls):
        return []

    def load_template(self, path, template_id=""):
        return {}

    def search(self, request):
        return [{"title": "AI 应用开发实习生"}], "demo"

    def analyze_jds(self, top_n=None):
        return list(self.last_jds)

    def build_resumes(self, *args, **kwargs):
        self.last_matches = [{"score": 80, "fit": {"can_generate": True}}]
        self.last_resumes = [{
            "jd": self.last_jds[0],
            "match": self.last_matches[0],
            "resume": {"summary": "", "skills": []},
        }]
        return self.last_resumes

    def generate_resumes(self, *args, **kwargs):
        self.repair_calls += 1
        resume = {"summary": "", "skills": []} if self.always_bad else GOOD_RESUME
        self.last_resumes = [{
            "jd": self.last_jds[0],
            "match": self.last_matches[0],
            "resume": resume,
        }]
        return self.last_resumes

    def prepare_questions(self, *args, **kwargs):
        return []

    def export_all(self):
        return {"md": "resume.md"}


def test_pipeline_repairs_low_quality_resume_once():
    service = _RepairService()
    graph = build_graph(service=service, llm=None)
    result = run_pipeline(
        graph,
        user_input="AI 应用开发 实习",
        profile_text="某公司 后端实习生 2025.06-2025.12 实现检索接口，把响应时间降低 20% 接口测试覆盖 18 个用例",
        confirmed_request={"query": "AI 应用开发 实习"},
    )
    assert result["stage"] == "done"
    assert service.repair_calls == 1
    assert result["repair_attempts"] == 1
    assert result["quality_audit"]["score"] >= 80
    assert result["packages"][0]["resume"]["summary"]


def test_pipeline_bounds_repair_attempts():
    service = _RepairService(always_bad=True)
    graph = build_graph(service=service, llm=None)
    result = run_pipeline(
        graph,
        user_input="AI 应用开发 实习",
        profile_text="某公司 后端实习生 2025.06-2025.12 实现检索接口，把响应时间降低 20% 接口测试覆盖 18 个用例",
        confirmed_request={"query": "AI 应用开发 实习"},
    )
    assert result["stage"] == "done"
    assert service.repair_calls == 2
    assert result["repair_attempts"] == 2
