"""零 Key 演示数据。

演示模式不访问模型和真实招聘接口，用固定、明确标注为演示的岗位与候选人
数据走通「搜索 → 选岗 → 生成 → 预览 → 下载」全流程，方便公开部署和录屏。
所有公司、学校、项目均为虚构，不对应任何真实个人。
"""

from __future__ import annotations

import json
import urllib.parse

from career_copilot.company_tags import company_tag
from career_copilot.resume_quality import audit_resume
from career_copilot.style_profiles import profile_layout, select_style_profile

DEMO_NAME = "陈同学"
DEMO_CONTACT = {"email": "demo@example.com", "phone": "", "wechat": "", "homepage": ""}
DEMO_PROFILE = """陈同学，本科在读，计算机科学与技术，2024.09-2028.06，示例大学。
求职方向：AI 应用开发实习生，城市上海，可实习 4 天/周，可连续实习 6 个月。
技能：Python、FastAPI、LangGraph、LangChain、RAG、SQL、Git、Docker。
项目：简历优化 Agent（LangGraph + RAG），把岗位 JD 和候选人素材对齐，生成有依据的定制简历；
岗位搜索助手（FastAPI + SQLite），聚合公开岗位信息并做匹配排序。
实习：某互联网公司 AI 应用开发实习生（2025.06-2026.01），负责检索链路和评测脚本。
"""

_DEMO_JOBS = [
    {
        "title": "AI 应用开发实习生",
        "company": "示例科技",
        "city": "上海",
        "salary": "200-300/天",
        "skills": ["Python", "FastAPI", "LangGraph", "RAG", "SQL", "Git"],
        "responsibilities": [
            "参与 AI 应用后端与 Agent 工作流开发，使用 Python、FastAPI 和 LangGraph。",
            "搭建 RAG 检索与评测链路，定位召回和生成质量问题。",
            "与产品、算法协作，把原型迭代为可演示、可回归的版本。",
        ],
        "requirements": [
            "熟悉 Python，了解 FastAPI 或同类 Web 框架。",
            "了解 LangChain / LangGraph / RAG 中至少一种。",
            "有 SQL、Git 基础，能独立排查问题。",
        ],
    },
    {
        "title": "后端开发实习生（AI 方向）",
        "company": "示例网络",
        "city": "杭州",
        "salary": "180-260/天",
        "skills": ["Python", "FastAPI", "SQL", "Redis", "Docker", "Git"],
        "responsibilities": [
            "参与 AI 业务后端接口开发，使用 Python 和 FastAPI。",
            "完善 SQL 数据读写与缓存，补充接口测试。",
            "使用 Docker 和 Git 完成本地开发与联调。",
        ],
        "requirements": [
            "熟悉 Python 基础与常见数据结构。",
            "了解 SQL、Redis、Docker 和 Git。",
            "每周可实习 4 天以上。",
        ],
    },
    {
        "title": "测试开发实习生",
        "company": "示例数据",
        "city": "上海",
        "salary": "180-250/天",
        "skills": ["Python", "pytest", "SQL", "Git", "FastAPI"],
        "responsibilities": [
            "为 AI 应用接口编写 pytest 自动化测试。",
            "用 SQL 构造和校验测试数据，跟踪缺陷闭环。",
            "维护测试脚本和持续集成配置。",
        ],
        "requirements": [
            "熟悉 Python，了解 pytest。",
            "了解 SQL 和 Git 基本操作。",
            "做事细致，能复现和描述问题。",
        ],
    },
]


def demo_jd(index: int = 0) -> dict:
    """返回一份固定演示 JD，不访问模型。"""
    item = dict(_DEMO_JOBS[index % len(_DEMO_JOBS)])
    item.update({
        "id": f"demo-{index + 1}",
        "source": "demo",
        "url": f"demo://job/{index + 1}",
        "description": "离线演示岗位，仅用于验证产品流程，不代表真实招聘需求。",
    })
    return item


def demo_jds(limit: int = 3) -> list[dict]:
    return [demo_jd(index) for index in range(max(1, min(limit, len(_DEMO_JOBS))))]


def demo_search_rows(query: str, category: str = "jobs", limit: int = 3) -> list[dict]:
    """固定演示搜索结果；链接指向 BOSS 直聘站内搜索，明确标注演示。"""
    query = str(query or "AI 应用开发 实习").strip()
    target = f"https://www.zhipin.com/web/geek/job?query={urllib.parse.quote(query)}"
    rows = []
    for index, item in enumerate(demo_jds(limit)):
        url = f"{target}&cc_demo={index + 1}"
        rows.append({
            "source": "demo",
            "external_id": f"demo-{index + 1}",
            "category": category,
            "query": query,
            "title": item["title"],
            "url": url,
            "site_name": "BOSS 直聘（演示）",
            "snippet": f"{item['company']} · {item['city']} · {item['salary']}，离线演示岗位。",
            "summary": "离线演示数据，仅用于验证搜索、匹配、生成和导出流程。",
            "published_at": "",
            "fetched_at": "",
            "raw_json": json.dumps(item, ensure_ascii=False),
        })
    return rows


def demo_resume(jd: dict | None = None) -> dict:
    """返回一份结构完整、可导出、明确虚构的演示简历。"""
    jd = jd or demo_jd()
    title = str(jd.get("title") or "AI 应用开发实习生")
    return {
        "summary": f"计算机本科在读，目标 {title}；有 Python/FastAPI 后端与 LangGraph/RAG 项目实践。",
        "self_evaluation": "",
        "skills": ["Python", "FastAPI", "LangGraph", "LangChain", "RAG", "SQL", "Git", "Docker"],
        "skill_groups": [
            {"label": "后端", "items": ["Python", "FastAPI", "SQL"]},
            {"label": "AI 应用", "items": ["LangGraph", "LangChain", "RAG"]},
            {"label": "工程", "items": ["Git", "Docker"]},
        ],
        "experience": [{
            "company": "某互联网公司",
            "role": "AI 应用开发实习生",
            "period": "2025.06-2026.01",
            "background": "面向内部知识库的问答与检索链路。",
            "responsibilities": [
                "使用 Python 和 FastAPI 维护检索接口，补充 18 个接口测试用例。",
                "用 LangGraph 编排检索、重排和生成节点，定位 3 类召回失败。",
            ],
            "outcomes": [
                "将评测集 Top-3 召回率从 62% 提升到 81%，平均响应时间降低 24%。",
            ],
            "bullets": [],
        }],
        "projects": [
            {
                "name": "简历优化 Agent",
                "role": "独立开发",
                "period": "2025.09-2025.12",
                "background": "把岗位 JD 与候选人真实素材对齐，生成有依据的定制简历。",
                "responsibilities": [
                    "用 LangGraph 设计解析、匹配、生成、质检 4 段工作流。",
                    "用 RAG 检索项目素材，加入证据台账和低匹配拦截。",
                ],
                "outcomes": [
                    "在 18 个真实岗位上把 JD 覆盖率从 0 提升到 30%，导出 PDF 一次通过率 100%。",
                ],
                "tech_stack": ["Python", "LangGraph", "RAG", "SQLite"],
                "link": "",
            },
            {
                "name": "岗位搜索助手",
                "role": "独立开发",
                "period": "2025.03-2025.06",
                "background": "聚合公开岗位信息，按技能和城市做匹配排序。",
                "responsibilities": [
                    "用 FastAPI 提供搜索和反馈接口，SQLite 持久化岗位与反馈。",
                    "补充 pytest 用例，覆盖搜索、反馈和导出路径。",
                ],
                "outcomes": [
                    "把重复岗位去重率提升到 92%，单次搜索平均耗时控制在 1.8 秒。",
                ],
                "tech_stack": ["Python", "FastAPI", "SQLite", "pytest"],
                "link": "",
            },
        ],
        "education": [{
            "school": "示例大学",
            "degree": "本科",
            "major": "计算机科学与技术",
            "period": "2024.09-2028.06",
            "honors": [],
        }],
        "courses": ["数据结构", "数据库系统", "操作系统", "计算机网络"],
        "extra_sections": [],
        "awards": [],
        "suggestions": [],
        "warnings": [],
        "notice": "演示数据：公司、学校、项目均为虚构，仅用于展示产品流程。",
        "style_profile": "tech",
        "layout": {},
    }


def build_demo_resume(jd: dict | None = None) -> dict:
    """补齐样式与质量报告，供 Web/PDF/DOCX 直接使用。"""
    jd = jd or demo_jd()
    resume = demo_resume(jd)
    style = select_style_profile(jd, DEMO_PROFILE, {})
    resume["style_profile"] = style.get("id")
    resume["layout"] = profile_layout(style)
    for item in resume.get("experience") or []:
        item["company_tag"] = company_tag(item.get("company"))
    resume["quality"] = audit_resume(
        resume, jd, profile_text=DEMO_PROFILE, project_profiles=[],
    )
    return resume
