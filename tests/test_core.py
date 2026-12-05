"""核心纯逻辑测试：意图解析、JD 结构化、匹配、简历清洗、导出。"""

from __future__ import annotations

import json
import sys

from career_copilot.company_brand import brand_for
from career_copilot.company_tags import company_tag
from career_copilot.exporters import write_report, write_resume
from career_copilot.intent import parse_json_object, parse_user_request, rule_request
from career_copilot.jd import (
    clean_job_title,
    company_from_title,
    is_job_board,
    jd_fallback,
    jd_from_row,
    normalize_jd,
    parse_jd,
)
from career_copilot.matcher import match_profile, rank_matches
from career_copilot.query_expansion import expand_job_queries
from career_copilot.resume import (
    EMPTY_RESUME,
    _drop_first_person,
    _is_low_value_detail,
    _shorten_text,
    generate_resume,
    resume_plain_text,
)
from career_copilot.resume_quality import audit_resume
from career_copilot.resume_style import audit_style
from career_copilot.service import job_link_kind
from career_copilot.style_profiles import select_style_profile, style_to_text
from career_copilot.template_fill import fill_docx_template
from career_copilot.trusted_sites import site_info
from tests.fakes import FakeLLM


def test_rule_request_extracts_city_and_role(settings):
    request = rule_request("想找广州的 Java 后端校招岗位，近一周的", settings)
    assert request["city"] == "广州"
    assert "Java" in request["query"]
    assert request["freshness"] == "oneWeek"
    assert request["category"] == "jobs"


def test_parse_user_request_auto_searches_without_confirmation(settings):
    """用户描述直接产出搜索参数，不存在确认字段。"""
    request = parse_user_request("深圳 Python 算法实习", settings=settings)
    assert request["query"]
    assert "confirm" not in request
    assert "action" not in request


def test_parse_user_request_uses_llm_json(settings):
    llm = FakeLLM([
        '{"query":"上海 前端 校招","category":"jobs","limit":5,"city":"上海"}'
    ])
    request = parse_user_request("帮我找前端工作", llm=llm, settings=settings)
    assert request["query"] == "上海 前端 校招"
    assert request["limit"] == 5
    assert request["category"] == "jobs"


def test_parse_json_object_handles_markdown_fence():
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_object_reads_a_message_content_not_repr():
    """真实模型返回 AIMessage 对象，必须取 .content 而不是 str(对象)。"""
    from langchain_core.messages import AIMessage

    payload = json.dumps({
        "summary": "Java 后端", "skills": ["Java", "Spring"],
        "experience": [{"company": "某公司", "role": "后端", "period": "2024", "bullets": ["写接口"]}],
    }, ensure_ascii=False)
    message = AIMessage(content=f"```json\n{payload}\n```")
    parsed = parse_json_object(message)
    assert parsed["summary"] == "Java 后端"
    assert parsed["skills"] == ["Java", "Spring"]
    assert parsed["experience"][0]["company"] == "某公司"


def test_jd_fallback_extracts_skills_experience_education():
    text = (
        "Java 后端工程师\n"
        "岗位职责：负责订单系统开发，使用 Java、Spring Boot 与 Redis。\n"
        "任职要求：3-5年经验，本科及以上学历，熟悉 SQL 和 Docker。\n"
    )
    jd = jd_fallback(text)
    assert "Java" in jd["skills"]
    assert "SQL" in jd["skills"]
    assert jd["experience"] == "3-5年"
    assert jd["education"] == "本科"
    assert jd["responsibilities"]


def test_parse_jd_uses_llm_and_normalizes(settings):
    payload = {
        "title": "后端工程师", "skills": ["Java", "Redis"],
        "responsibilities": ["开发服务"], "requirements": ["3年经验"],
    }
    llm = FakeLLM(["```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"])
    jd = parse_jd("原始 JD", llm=llm, settings=settings)
    assert jd["title"] == "后端工程师"
    assert jd["skills"] == ["Java", "Redis"]
    assert jd["raw_text"] == "原始 JD"


def test_parse_jd_falls_back_on_bad_llm(settings):
    llm = FakeLLM(["not json at all"])
    jd = parse_jd("Python 开发，要求 Python 和 SQL，本科", llm=llm, settings=settings)
    assert "Python" in jd["skills"]


def test_normalize_jd_clamps_lists():
    jd = normalize_jd({"skills": ["a"] * 30, "responsibilities": "单条职责"})
    assert len(jd["skills"]) == 15
    assert jd["responsibilities"] == ["单条职责"]


def test_clean_job_title_strips_board_noise():
    raw = "「校招-后端开发工程师(A50681)招聘」_水滴公司招聘-BOSS直聘"
    assert clean_job_title(raw) == "校招-后端开发工程师"
    assert company_from_title(raw) == "水滴公司"
    assert is_job_board("BOSS直聘") is True
    assert is_job_board("水滴公司") is False
    assert normalize_jd({"title": raw})["title"] == "校招-后端开发工程师"


def test_resume_plain_text_orders_education_before_skills_and_self_eval_last():
    resume = {
        "summary": "概述", "self_evaluation": "自评",
        "skills": ["Java"],
        "experience": [{"company": "某公司", "role": "后端", "bullets": ["开发接口"]}],
        "education": [{"school": "某大学", "degree": "本科", "major": "计算机"}],
    }
    text = resume_plain_text(resume, "张三")
    assert text.index("教育背景") < text.index("专业技能") < text.index("工作经历")
    assert text.index("工作经历") < text.index("自我评价")


def test_resume_plain_text_marks_missing_education():
    text = resume_plain_text({"summary": "概述"}, "张三")
    assert "教育背景" in text
    assert "待补充" in text


def test_merge_duplicate_project_experience():
    """同一项目既在经历又在项目时，合并到项目经历，不留重复。"""
    payload = {
        "summary": "后端", "skills": [],
        "experience": [{"company": "校园二手书", "role": "后端开发",
                        "period": "2024.09-2025.06",
                        "bullets": ["使用 Redis 优化检索"]}],
        "projects": [{"name": "校园二手书平台后端", "bullets": ["实现图书检索接口"], "tech": ["Python"]}],
        "education": [], "suggestions": [],
    }
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    profile = "校园二手书 校园二手书平台后端 后端开发 2024.09-2025.06"
    resume = generate_resume(profile, {}, {}, llm)
    assert resume["experience"] == []
    assert len(resume["projects"]) == 1
    project = resume["projects"][0]
    assert "实现图书检索接口" in project["bullets"]
    assert "使用 Redis 优化检索" in project["bullets"]
    assert project["role"] == "后端开发"
    assert project["period"] == "2024.09-2025.06"



def test_resume_clean_dedupes_similar_bullets_and_strips_code_refs():
    payload = {
        "summary": "后端开发", "skills": [],
        "projects": [{"name": "图书平台", "bullets": [
            "实现图书检索接口，支持关键词与分类分页查询，并接入 Redis 缓存",
            "用 FastAPI 实现图书检索接口，支持关键词与分类分页查询，并接入 Redis 缓存，支撑日均约 5000 次查询",
            "在 order_service.py 中实现订单状态流转",
        ]}],
        "education": [], "suggestions": [],
    }
    profile = "图书平台 FastAPI Redis 日均约 5000 次查询 订单状态流转"
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    resume = generate_resume(profile, {}, {}, llm)
    bullets = resume["projects"][0]["bullets"]
    assert len(bullets) == 2, bullets  # 语义重复的检索接口 bullet 被合并
    assert all("order_service.py" not in b for b in bullets)
    assert any("订单状态流转" in b for b in bullets)


def test_match_profile_prefers_real_skills():
    jd = {"title": "Java 后端", "skills": ["Java", "Redis", "Kubernetes"],
          "responsibilities": ["负责后端开发"], "requirements": []}
    result = match_profile("我会 Java 和 Redis，做过后端开发", jd)
    assert "Java" in result["matched_skills"]
    assert "Kubernetes" in result["missing_skills"]
    assert 0 <= result["score"] <= 100


def test_rank_matches_sorts_by_score():
    jds = [
        {"title": "前后端", "skills": ["Java", "Python"]},
        {"title": "算法", "skills": ["Go", "Kubernetes"]},
    ]
    results = rank_matches("熟悉 Java 和 Python", jds)
    assert results[0]["score"] >= results[1]["score"]


def test_zero_experience_form_builds_structured_entries():
    payload = {
        "summary": "", "skills": [], "projects": [], "experience": [],
        "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "市场营销专业", {"title": "数据运营", "skills": ["SQL", "Python"]},
        {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        zero_experience={
            "course": "校园二手平台｜后端负责人｜用 Spring Boot 做商品与订单接口｜上线 3 个月用户增长 10%",
            "campus": "学生会宣传部｜干事｜负责招新报名与现场流程｜完成 120 名新生登记",
        },
    )
    assert resume["projects"][0]["name"] == "校园二手平台"
    assert "Spring Boot" in " ".join(resume["projects"][0]["bullets"])
    assert resume["experience"][0]["company"] == "学生会宣传部"
    assert any("补充的课程项目" in warning for warning in resume["warnings"])
    assert not any("最小项目" in item for item in resume["suggestions"])


def test_zero_experience_gets_minimal_project_plan():
    payload = {
        "summary": "", "skills": [], "projects": [], "experience": [],
        "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "市场营销专业，没有实习", {"title": "数据运营", "skills": ["SQL", "Python"]},
        {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        profile_fields={"education": [{
            "school": "某大学", "degree": "本科", "major": "市场营销",
        }]},
    )
    assert resume["experience"] == []
    assert resume["projects"] == []
    assert any("最小项目" in item for item in resume["suggestions"])
    assert any("没有实习/项目" in warning for warning in resume["warnings"])


def test_generate_resume_rejects_fabrication(settings):
    """模型虚构字段时，清洗层仍保留结构；建议与正文分离由提示词约束。"""
    payload = {
        "summary": "Java 后端开发",
        "skills": ["Java"],
        "experience": [{"company": "某公司", "role": "实习", "bullets": ["开发接口"]}],
        "education": [],
        "suggestions": ["补充 Kubernetes 经验"],
    }
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    resume = generate_resume("我会 Java", {}, {}, llm)
    assert resume["summary"] == "Java 后端开发"
    assert "补充 Kubernetes 经验" in resume["suggestions"]
    assert "Kubernetes" not in resume["skills"]
    assert resume["experience"] == []
    assert resume["warnings"]


def test_generate_resume_without_llm_returns_empty_with_warning():
    resume = generate_resume("背景", {}, {}, None)
    assert all(resume[key] == value for key, value in EMPTY_RESUME.items() if key != "warnings")
    assert resume["warnings"]


def test_generate_resume_keeps_confirmed_highlight_numbers():
    """用户确认的亮点并入 fact_source，其独有的数字不被防幻觉清洗误删。"""
    highlighted = "将查询接口 QPS 提升至 3000，降低 DB 负载 60%"
    payload = {
        "summary": "Java 后端", "skills": ["Java"],
        "projects": [{"name": "图书平台", "bullets": [highlighted]}],
        "education": [], "suggestions": [],
    }
    llm = FakeLLM([json.dumps(payload, ensure_ascii=False)])
    # profile_text 里不含 3000，只有用户确认的亮点里有
    resume = generate_resume(
        "我会 Java", {}, {}, llm,
        highlights=[{"scope": "项目：图书平台", "text": highlighted}],
    )
    bullets = resume["projects"][0]["bullets"]
    assert any("3000" in bullet for bullet in bullets), bullets


def test_generate_resume_builds_confirmed_project_from_code_points():
    """用户确认「全是我做的」后，模型漏写项目时也要从代码工作点补出项目经历。"""
    projects = [{
        "name": "校园二手书平台",
        "one_liner": "校园二手书交易",
        "source_url": "https://github.com/me/book",
        "tech_stack": ["Spring Boot", "MySQL"],
        "features": ["图书检索"],
        "code_points": [
            {"summary": "实现图书检索接口", "files": ["src/search.py"]},
            {"summary": "接入 Redis 缓存热点数据", "files": ["src/cache.py"]},
        ],
    }]
    attribution = {"projects": [
        {"project_index": 0, "name": "校园二手书平台", "all_mine": True},
    ]}
    payload = {"summary": "", "skills": [], "projects": [],
               "experience": [], "education": [], "suggestions": []}
    resume = generate_resume(
        "我会 Java", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        project_profiles=projects, attribution=attribution,
    )
    assert resume["projects"], resume
    item = resume["projects"][0]
    assert item["name"] == "校园二手书平台"
    assert item["link"] == "https://github.com/me/book"
    assert any("图书检索" in bullet for bullet in item["bullets"])
    assert "Spring Boot" in item["tech"]
    assert any("补全项目经历" in warning for warning in resume["warnings"])


def test_generate_resume_repairs_identity_and_keeps_second_project():
    """模型漏写职位名或只写一个项目时，从档案补齐，不丢第二个相关项目。"""
    profile = (
        "【实习/工作经历】\n"
        "1. 公司：字节跳动 | 职位：AI应用开发实习生 | 时间：2025.06-2026.01\n"
    )
    projects = [
        {
            "name": "通用领域文档助手",
            "one_liner": "领域配置化的 LangGraph 文档助手",
            "tech_stack": ["Python", "LangGraph"],
            "features": ["实现多节点对话流程"],
        },
        {
            "name": "job-market-agent",
            "one_liner": "带意图确认的岗位搜索 Agent",
            "tech_stack": ["Python", "LangGraph"],
            "features": ["实现意图确认与工具调用"],
        },
    ]
    payload = {
        "summary": "AI 应用开发",
        "skills": ["Python"],
        "experience": [{"company": "字节跳动", "background": "参与 AI 应用开发"}],
        "projects": [{
            "name": "通用领域文档助手",
            "background": "领域配置化的 LangGraph 文档助手",
            "responsibilities": ["实现多节点对话流程"],
        }],
        "education": [],
        "suggestions": [],
    }
    resume = generate_resume(
        profile, {"title": "AI应用开发", "skills": ["Python"]}, {},
        FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        project_profiles=projects,
    )
    assert resume["experience"][0]["role"] == "AI应用开发实习生"
    assert resume["experience"][0]["period"] == "2025.06-2026.01"
    names = {item["name"] for item in resume["projects"]}
    assert "通用领域文档助手" in names
    assert "job-market-agent" in names


def test_generate_resume_prompt_carries_attribution():
    prompts = []

    class CaptureLLM:
        def invoke(self, messages):
            prompts.append(messages[0].content)
            return json.dumps({
                "summary": "", "skills": [], "projects": [],
                "experience": [], "education": [], "suggestions": [],
            }, ensure_ascii=False)

    projects = [{"name": "P", "tech_stack": ["Java"],
                 "code_points": [{"summary": "实现检索"}]}]
    attribution = {"projects": [{"project_index": 0, "name": "P", "all_mine": True}]}
    generate_resume("我会 Java", {}, {}, CaptureLLM(),
                    project_profiles=projects, attribution=attribution)
    main_prompt = prompts[0]
    assert "全部为本人完成" in main_prompt
    assert "必须写入 projects" in main_prompt
    # 主提示词漏写项目时会追加一次聚焦包装调用
    assert len(prompts) == 2
    assert "背景" in prompts[1] and "职责" in prompts[1]


def test_experience_detail_enriches_selected_work():
    main_payload = {
        "summary": "", "skills": [],
        "experience": [{"company": "某公司", "role": "后端实习",
                        "period": "2025.07-2025.09", "bullets": []}],
        "projects": [], "education": [], "suggestions": [],
    }
    detail_payload = {
        "company": "某公司", "role": "后端实习", "period": "2025.07-2025.09",
        "background": "活动报名系统需要支撑高峰期并发报名。",
        "responsibilities": [
            "实现报名与库存校验接口，基于数据库乐观锁避免超卖",
            "接入 Redis 缓存热点活动数据，降低数据库压力",
        ],
        "outcomes": ["支撑日均 5000 次报名", "重复报名问题归零"],
        "tech": ["Java", "Redis"],
    }
    attribution = {"experiences": [{
        "exp_index": 0, "company": "某公司", "role": "后端实习",
        "period": "2025.07-2025.09",
        "selected": ["实现报名与库存校验接口", "接入 Redis 缓存热点活动数据"],
        "description": "活动报名系统日均 5000 次报名。",
    }]}
    resume = generate_resume(
        "我在某公司做后端实习", {}, {},
        FakeLLM([
            json.dumps(main_payload, ensure_ascii=False),
            json.dumps(detail_payload, ensure_ascii=False),
        ]),
        attribution=attribution,
    )
    item = resume["experience"][0]
    assert item["background"].startswith("活动报名")
    assert len(item["responsibilities"]) == 2
    assert len(item["outcomes"]) == 2
    assert item["bullets"] == []
    assert any("润色工作经历" in warning for warning in resume["warnings"])


def test_confirmed_experience_candidates_fill_bullets():
    payload = {
        "summary": "", "skills": [],
        "experience": [{"company": "字节跳动", "role": "后端实习",
                        "period": "2025.07-2025.09", "bullets": []}],
        "projects": [], "education": [], "suggestions": [],
    }
    attribution = {"experiences": [{
        "exp_index": 0, "company": "字节跳动",
        "selected": ["实现订单接口开发与联调"], "description": "",
    }]}
    resume = generate_resume(
        "我在字节跳动做过后端实习", {}, {},
        FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        attribution=attribution,
    )
    assert resume["experience"][0]["bullets"] == ["实现订单接口开发与联调"]
    assert any("补充工作经历" in warning for warning in resume["warnings"])


def test_courses_from_extra_notes_are_rendered():
    payload = {
        "summary": "", "skills": [], "projects": [], "experience": [],
        "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "计算机专业", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        extra_notes="请在简历加一栏主修课程：数据结构、操作系统、计算机网络",
    )
    assert resume["courses"] == ["数据结构", "操作系统", "计算机网络"]
    text = resume_plain_text(resume, "张三")
    assert "【主修课程】" in text
    assert "数据结构、操作系统、计算机网络" in text


def test_courses_request_without_list_falls_back_to_major():
    payload = {
        "summary": "", "skills": [], "projects": [], "experience": [],
        "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "计算机专业", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        profile_fields={"education": [{
            "school": "某大学", "degree": "本科", "major": "计算机科学与技术",
        }]},
        extra_notes="在简历里加一栏我的主修课程",
    )
    assert "数据结构" in resume["courses"]
    assert any("按你的专业生成" in warning for warning in resume["warnings"])


def test_profile_fields_to_text_includes_courses():
    from career_copilot.clarify import profile_fields_to_text

    text = profile_fields_to_text({"courses": "数据结构、操作系统"})
    assert "主修课程：数据结构、操作系统" in text


def test_extra_section_from_notes_is_rendered():
    payload = {
        "summary": "", "skills": [], "projects": [], "experience": [],
        "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "计算机专业", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        extra_notes="请在简历加一栏证书：CET-6、计算机二级",
    )
    assert resume["extra_sections"] == [
        {"title": "证书", "items": ["CET-6", "计算机二级"]},
    ]
    text = resume_plain_text(resume, "张三")
    assert "【证书】" in text
    assert "CET-6" in text


def test_extra_section_without_content_warns():
    payload = {
        "summary": "", "skills": [], "projects": [], "experience": [],
        "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "计算机专业", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        extra_notes="在简历里加一栏校园经历",
    )
    assert resume["extra_sections"] == []
    assert any("没有给出具体内容" in warning for warning in resume["warnings"])


def test_courses_request_is_not_duplicated_as_extra_section():
    payload = {
        "summary": "", "skills": [], "projects": [], "experience": [],
        "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "计算机专业", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
        profile_fields={"education": [{
            "school": "某大学", "degree": "本科", "major": "计算机科学与技术",
        }]},
        extra_notes="加一栏主修课程：数据结构、操作系统",
    )
    assert resume["courses"] == ["数据结构", "操作系统"]
    assert all(section["title"] != "主修课程" for section in resume["extra_sections"])


def test_generate_resume_injects_role_style_profile():
    prompts = []

    class CaptureLLM:
        def invoke(self, messages):
            prompts.append(messages[0].content)
            return json.dumps({
                "summary": "", "skills": [], "projects": [],
                "experience": [], "education": [], "suggestions": [],
            }, ensure_ascii=False)

    generate_resume("负责财务审计与内控", {"title": "审计专员"}, {}, CaptureLLM())
    assert "金融财务审计类" in prompts[0]
    assert "白底黑字" in prompts[0]


def test_docx_template_placeholders_are_filled(tmp_path):
    from docx import Document

    template = tmp_path / "template.docx"
    source = Document()
    source.add_paragraph("{{ name }}")
    source.add_paragraph("{% for e in experience %}{{ e.company }} - {{ e.role }}{% endfor %}")
    source.save(template)
    output = tmp_path / "filled.docx"
    resume = {
        "experience": [{"company": "字节跳动", "role": "后端实习"}],
        "projects": [], "education": [], "skills": [],
    }
    ok, reason = fill_docx_template(
        template, output, resume, {"title": "后端"}, "张三",
        contact={"phone": "13800000000"},
    )
    assert ok, reason
    text = "\n".join(p.text for p in Document(output).paragraphs)
    assert "张三" in text and "字节跳动 - 后端实习" in text


def test_generate_resume_injects_extra_notes():
    prompts = []

    class CaptureLLM:
        def invoke(self, messages):
            prompts.append(messages[0].content)
            return json.dumps({
                "summary": "", "skills": [], "projects": [],
                "experience": [], "education": [], "suggestions": [],
            }, ensure_ascii=False)

    note = "希望突出性能优化；简历控制在一页。"
    generate_resume("我会 Java", {"title": "后端"}, {}, CaptureLLM(),
                    extra_notes=note)
    assert note in prompts[0]


def test_generate_resume_prompt_includes_packaging():
    """包装心法必须真正进入主简历提示词，而不是只加载不注入。"""
    prompts = []

    class CaptureLLM:
        def invoke(self, messages):
            prompts.append(messages[0].content)
            return json.dumps({
                "summary": "", "skills": [], "projects": [],
                "experience": [], "education": [], "suggestions": [],
            }, ensure_ascii=False)

    generate_resume("我会 Java", {}, {}, CaptureLLM())
    assert "包装心法" in prompts[0]
    assert "用「作品」代替「经历」" in prompts[0]
    assert "skill_groups" in prompts[0]


def test_generate_resume_prompt_marks_confirmed_project():
    """确认归属后，项目素材里不能再出现「待你补充个人贡献」的提示。"""
    prompts = []

    class CaptureLLM:
        def invoke(self, messages):
            prompts.append(messages[0].content)
            return json.dumps({
                "summary": "", "skills": [], "projects": [],
                "experience": [], "education": [], "suggestions": [],
            }, ensure_ascii=False)

    projects = [{"name": "P", "tech_stack": ["Java"],
                 "code_points": [{"summary": "实现 A"}]}]
    attribution = {"projects": [{"project_index": 0, "name": "P", "all_mine": True}]}
    generate_resume("我会 Java", {}, {}, CaptureLLM(),
                    project_profiles=projects, attribution=attribution)
    assert "【已确认】" in prompts[0]
    assert "待你补充" not in prompts[0]


def test_generate_resume_enriches_project_with_background_and_outcomes():
    projects = [{
        "name": "通用领域文档目录",
        "tech_stack": ["Python", "LangGraph"],
        "features": ["多格式解析"],
        "code_points": [{"summary": "实现文本切片", "files": ["a.py"]}],
    }]
    attribution = {"projects": [
        {"project_index": 0, "name": "通用领域文档目录", "all_mine": True},
    ]}
    main_payload = {"summary": "", "skills": [], "projects": [],
                    "experience": [], "education": [], "suggestions": []}
    detail_payload = {
        "name": "通用领域文档目录",
        "role": "核心开发",
        "period": "",
        "background": "企业文档格式不一，检索前需要统一解析与切片。",
        "responsibilities": ["实现基于语义边界的文本切片算法", "设计只读 SQL 守卫与越界校验"],
        "outcomes": ["支持 PDF/Word/Excel/图片多格式解析", "切片与检索链路的单元测试全覆盖"],
        "tech": ["Python", "LangGraph"],
    }
    llm = FakeLLM([
        json.dumps(main_payload, ensure_ascii=False),
        json.dumps(detail_payload, ensure_ascii=False),
    ])
    resume = generate_resume("背景", {}, {}, llm, project_profiles=projects,
                             attribution=attribution)
    item = resume["projects"][0]
    assert item["background"].startswith("企业文档")
    assert len(item["responsibilities"]) == 2
    assert len(item["outcomes"]) == 2
    assert item["bullets"] == []
    assert "Python" in item["tech"]
    assert any("补充背景/职责/成果" in warning for warning in resume["warnings"])


def test_resume_plain_text_renders_project_sections():
    resume = {
        "projects": [{
            "name": "P", "role": "", "period": "",
            "background": "要解决的问题",
            "responsibilities": ["实现 A", "实现 B"],
            "outcomes": ["通过 40 题评测"],
            "bullets": [],
            "tech": ["Python"],
        }],
    }
    text = resume_plain_text(resume)
    assert "背景：要解决的问题" in text
    assert "  - 实现 A" in text
    assert "  - 成果：通过 40 题评测" in text


def test_resume_plain_text_renders_experience_sections():
    resume = {"experience": [{
        "company": "某公司", "role": "后端实习", "period": "2025.07-2025.09",
        "background": "订单系统需要重构",
        "responsibilities": ["实现订单接口"],
        "outcomes": ["接口耗时降低 30%"],
        "bullets": [],
    }]}
    text = resume_plain_text(resume)
    assert "背景：订单系统需要重构" in text
    assert "  - 实现订单接口" in text
    assert "  - 成果：接口耗时降低 30%" in text


def test_awards_drop_ungrounded_organization():
    payload = {
        "summary": "", "skills": [],
        "awards": ["Apache Committer", "Kubernetes 社区贡献"],
        "projects": [], "experience": [], "education": [], "suggestions": [],
    }
    resume = generate_resume("参与 Apache Committer 开源项目", {}, {},
                             FakeLLM([json.dumps(payload, ensure_ascii=False)]))
    assert resume["awards"] == ["Apache Committer"]


def test_resume_plain_text_renders_awards():
    text = resume_plain_text({"awards": ["Apache Committer", "某竞赛一等奖"]})
    assert "【开源贡献与荣誉】" in text
    assert "  - Apache Committer" in text


def test_project_link_requires_grounded_http_url():
    payload = {
        "summary": "", "skills": [],
        "projects": [
            {"name": "图书平台", "link": "https://github.com/me/book", "bullets": []},
            {"name": "假项目", "link": "javascript:alert(1)", "bullets": []},
        ],
        "experience": [], "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "项目 图书平台 假项目 https://github.com/me/book", {}, {},
        FakeLLM([json.dumps(payload, ensure_ascii=False)]),
    )
    links = {item["name"]: item.get("link") for item in resume["projects"]}
    assert links["图书平台"] == "https://github.com/me/book"
    assert links["假项目"] == ""
    text = resume_plain_text(resume)
    assert "链接：https://github.com/me/book" in text


def test_skill_groups_drop_ungrounded_technology():
    payload = {
        "summary": "", "skills": ["Python"],
        "skill_groups": [
            {"label": "后端", "items": ["Python 服务开发", "Kubernetes 部署"]},
        ],
        "projects": [], "experience": [], "education": [], "suggestions": [],
    }
    resume = generate_resume("我会 Python，做过后端服务。", {}, {},
                             FakeLLM([json.dumps(payload, ensure_ascii=False)]))
    groups = resume["skill_groups"]
    assert groups and groups[0]["label"] == "后端"
    assert "Python 服务开发" in groups[0]["items"]
    assert all("Kubernetes" not in item for item in groups[0]["items"])


def test_resume_plain_text_renders_skill_groups():
    text = resume_plain_text({
        "skill_groups": [{"label": "后端", "items": ["Python", "MySQL"]}],
        "skills": ["Python", "MySQL"],
    })
    assert "后端：Python、MySQL" in text


def test_fallback_summary_uses_education_and_skills():
    profile_fields = {"education": [{
        "school": "某大学", "degree": "本科",
        "major": "计算机科学与技术", "period": "2024.09-2028.06",
    }]}
    payload = {"summary": "", "skills": ["Python", "FastAPI"],
               "projects": [{"name": "P", "bullets": ["实现 A"]}],
               "experience": [], "education": [], "suggestions": []}
    resume = generate_resume("背景 P 实现 A，掌握 Python、FastAPI", {}, {},
                             FakeLLM([json.dumps(payload, ensure_ascii=False)]),
                             profile_fields=profile_fields)
    assert "2028 届" in resume["summary"]
    assert "Python" in resume["summary"]


def test_profile_fields_to_text_includes_intent():
    from career_copilot.clarify import profile_fields_to_text

    text = profile_fields_to_text({
        "intended_role": "AI 应用开发",
        "intended_city": "广州",
        "intended_salary": "15-20K",
        "availability": "尽快到岗",
    })
    assert "【求职意向】" in text
    assert "期望岗位：AI 应用开发" in text
    assert "到岗时间：尽快到岗" in text


def test_write_resume_renders_intent_and_availability(tmp_path):
    resume = {"skills": [], "summary": "概述"}
    intent = {
        "intended_role": "AI 应用开发",
        "intended_salary": "15-20K",
        "availability": "尽快到岗",
    }
    write_resume(tmp_path / "i.md", "md", resume, {"title": "AI 应用开发"},
                 "张三", intent=intent)
    markdown = (tmp_path / "i.md").read_text(encoding="utf-8")
    assert "求职意向：AI 应用开发" in markdown
    assert "到岗时间：尽快到岗" in markdown

    write_resume(tmp_path / "i.pdf", "pdf", resume, {"title": "AI 应用开发"},
                 "张三", intent=intent)
    import pdfplumber
    with pdfplumber.open(tmp_path / "i.pdf") as pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "到岗时间：尽快到岗" in pdf_text


def test_job_link_kind_marks_discussion_and_company_pages():
    assert job_link_kind("https://www.nowcoder.com/job/21995") == "job"
    assert job_link_kind("https://www.nowcoder.com/discuss/353157") == "discussion"
    assert job_link_kind("https://www.zhipin.com/companys/abc.html") == "company"
    assert job_link_kind("https://www.zhipin.com/job_pk/abc.html") == "other"


def test_expand_job_queries_adds_role_aliases():
    queries = expand_job_queries("北京 AI应用开发 实习", city="北京")
    assert queries[0] == "北京 AI应用开发 实习"
    assert any("大模型应用开发" in query for query in queries)
    assert len(queries) <= 4


def test_audit_resume_flags_low_jd_coverage():
    resume = {
        "summary": "后端开发",
        "skills": ["Python"],
        "experience": [{
            "responsibilities": ["负责接口开发"],
            "outcomes": ["完成交付"],
        }],
    }
    report = audit_resume(resume, {"skills": ["Python", "Redis", "MySQL"]})
    assert report["keyword_coverage"] < 0.6
    assert report["warnings"]
    assert 0 <= report["style_score"] <= 100
    assert "style" in report


def test_audit_style_flags_skill_wall_and_long_bullets():
    resume = {
        "skills": [f"技能{i}" for i in range(30)],
        "experience": [{
            "responsibilities": ["负责" + "很长的描述" * 30],
            "outcomes": [],
        }],
    }
    report = audit_style(resume)
    assert report["style_score"] < 100
    assert any("技能" in item for item in report["warnings"])
    assert any("最长 bullet" in item for item in report["warnings"])


def test_style_profile_selection_by_role():
    assert select_style_profile({"title": "后端开发工程师"})["id"] == "tech"
    assert select_style_profile({"title": "审计专员"})["id"] == "finance"
    assert select_style_profile({"title": "UI 设计师"})["id"] == "design"
    assert select_style_profile({"title": "战略咨询顾问"})["id"] == "consulting"
    assert select_style_profile(
        {"title": "AI应用开发工程师", "requirements": ["内容生成"]}
    )["id"] == "tech"
    assert "金融财务审计类" in style_to_text(
        select_style_profile({"title": "审计专员"})
    )


def test_university_career_site_is_trusted():
    info = site_info(
        "https://career.nankai.edu.cn/correcruit/content/id/120585.html",
        "南开大学就业网", "后端开发招聘",
    )
    assert info["is_trusted"]
    assert info["site_label"] == "高校就业网"


def test_company_brand_badge_for_big_company():
    brand = brand_for("字节跳动")
    assert brand and brand["glyph"] == "B"
    assert brand_for("某创业公司") is None


def test_company_tag_matches_whitelist():
    assert company_tag("字节跳动") == "大厂实习"
    assert company_tag("腾讯科技") == "大厂实习"
    assert company_tag("某创业公司") == ""


def test_company_page_title_falls_back_to_query(settings):
    row = {
        "title": "尚恩近未来科技(北京)有限公司招聘」-BOSS直聘",
        "url": "https://www.zhipin.com/companys/abc.html",
        "query": "北京 后端开发 实习",
        "summary": "负责后端接口开发与维护，熟悉 Python、MySQL、Redis。",
    }
    jd = jd_from_row(row, None, settings, fetch=False)
    assert jd["title"] == "后端开发"
    assert "BOSS直聘" not in jd["title"]


def test_dedupe_outcomes_removes_restatement():
    payload = {
        "summary": "", "skills": [],
        "experience": [{
            "company": "某公司", "role": "后端实习", "period": "2025.01-2025.03",
            "responsibilities": ["基于 Go 开发并维护后端接口，完成需求拆解与联调，支撑业务上线"],
            "outcomes": ["支撑业务上线，完成需求拆解、编码与自测全流程交付"],
        }],
        "projects": [], "education": [], "suggestions": [],
    }
    resume = generate_resume(
        "某公司后端实习", {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)])
    )
    assert resume["experience"][0]["outcomes"] == []
    assert len(resume["experience"][0]["responsibilities"]) == 1


def test_pdf_and_docx_bold_outcome_keywords(tmp_path):
    resume = {
        "summary": "使用 Python 开发接口",
        "skills": ["Python"],
        "experience": [{
            "company": "某公司", "role": "后端实习", "period": "2025.01-2025.03",
            "responsibilities": ["使用 Python 开发接口，覆盖 3 个业务模块"],
            "outcomes": ["将接口平均耗时降低 30%"],
        }],
        "education": [], "projects": [], "suggestions": [],
    }
    write_resume(tmp_path / "b.pdf", "pdf", resume, {"title": "后端"}, "张三")
    import pdfplumber
    with pdfplumber.open(tmp_path / "b.pdf") as pdf:
        chars = pdf.pages[0].chars
    fonts = sorted({str(char.get("fontname")) for char in chars})
    if sys.platform.startswith("linux"):
        # Linux CI 的 WenQuanYi 只有常规字重，ReportLab 不会合成粗体；
        # PDF 这里只验证中文字体已嵌入，粗体语义由下面的 DOCX 断言覆盖。
        assert any(
            "WenQuanYi" in font or "Noto" in font or "Bold" in font
            for font in fonts
        ), f"pdf fonts={fonts}"
    else:
        assert any("Bold" in font for font in fonts), f"pdf fonts={fonts}"

    write_resume(tmp_path / "b.docx", "docx", resume, {"title": "后端"}, "张三")
    from docx import Document
    runs = [run for para in Document(tmp_path / "b.docx").paragraphs for run in para.runs]
    assert any(run.bold and ("降低" in run.text or "30%" in run.text)
               for run in runs), f"docx runs={[(r.text, r.bold) for r in runs]}"


def test_config_numbers_are_not_achievements():
    assert _is_low_value_detail("文本切片默认块大小 300 字符、重叠 50 字符")
    assert _is_low_value_detail("CSV 与 TSV 解析最多展示前 500 行")
    assert not _is_low_value_detail("将接口平均耗时降低 30%")


def test_docx_bolds_outcome_metrics(tmp_path):
    resume = {
        "experience": [{
            "company": "某公司", "role": "后端实习", "period": "2025.01-2025.03",
            "background": "负责接口性能优化",
            "responsibilities": ["负责订单接口开发"],
            "outcomes": ["将接口平均耗时降低 30%"],
        }],
        "education": [], "projects": [], "suggestions": [],
    }
    write_resume(tmp_path / "outcome.docx", "docx", resume, {"title": "后端"}, "张三")
    from docx import Document
    runs = [run for para in Document(tmp_path / "outcome.docx").paragraphs
            for run in para.runs]
    assert any(run.bold and ("降低" in run.text or "30%" in run.text)
               for run in runs)


def test_resume_plain_text_includes_suggestions():
    text = resume_plain_text({"summary": "概述", "suggestions": ["补技能"]}, "张三")
    assert "张三" in text
    assert "投递前建议" in text


def test_resume_cleaning_preserves_nested_lists_and_filters_ungrounded_numbers(settings):
    payload = {
        "summary": "Java 项目经验",
        "skills": ["Java", "Kubernetes"],
        "projects": [{
            "name": "P", "tech": ["Java", "React"],
            "bullets": ["实现检索", "性能提升 30%"],
        }],
        "education": [{"school": "某大学", "honors": ["奖学金", "虚构奖项"]}],
    }
    resume = generate_resume(
        "我会 Java。项目 P 使用 Java，实现检索。某大学，奖学金。",
        {}, {}, FakeLLM([json.dumps(payload, ensure_ascii=False)]),
    )
    assert resume["skills"] == ["Java"]
    assert resume["projects"][0]["tech"] == ["Java"]
    assert resume["projects"][0]["bullets"] == ["实现检索"]
    assert resume["education"][0]["honors"] == ["奖学金"]
    assert resume["warnings"]


def test_generate_resume_bad_json_returns_visible_warning(settings):
    resume = generate_resume("我会 Java", {}, {}, FakeLLM(["not-json"]))
    assert resume["summary"] == ""
    assert "JSON" in resume["warnings"][0]


def test_write_report_formats(tmp_path, sample_rows):
    for fmt, filename in (("csv", "results.csv"), ("json", "results.json"),
                          ("md", "report.md"), ("xlsx", "analysis.xlsx")):
        path = tmp_path / filename
        write_report(path, fmt, sample_rows, "Java 后端")
        assert path.is_file() and path.stat().st_size > 0


def test_write_resume_formats(tmp_path):
    resume = {"summary": "概述", "skills": ["Java"], "experience": [],
              "projects": [], "education": [], "suggestions": []}
    for fmt, filename in (("md", "resume.md"), ("json", "resume.json"),
                          ("docx", "resume.docx"), ("pdf", "resume.pdf")):
        path = tmp_path / filename
        write_resume(path, fmt, resume, {"title": "后端"}, "张三", "我会 Java",
                     contact={"phone": "13800138000", "email": "zhang@example.com"})
        assert path.is_file() and path.stat().st_size > 0
    markdown = (tmp_path / "resume.md").read_text(encoding="utf-8")
    assert "电话：13800138000" in markdown and "邮箱：zhang@example.com" in markdown
    exported = json.loads((tmp_path / "resume.json").read_text(encoding="utf-8"))
    assert exported["name"] == "张三"
    assert exported["contact"]["phone"] == "13800138000"
    from docx import Document
    docx_text = "\n".join(p.text for p in Document(tmp_path / "resume.docx").paragraphs)
    assert "13800138000" in docx_text
    import pdfplumber
    with pdfplumber.open(tmp_path / "resume.pdf") as pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "13800138000" in pdf_text and "zhang@example.com" in pdf_text


def test_write_resume_rich_layout_renders_all_sections(tmp_path):
    """字段齐全时，新版式（表格/分割线/技能 chips）在 DOCX 与 PDF 中都能正确落地。"""
    resume = {
        "summary": "Java 后端开发", "self_evaluation": "基础扎实",
        "skills": ["Java", "Spring Boot", "MySQL"],
        "experience": [{"company": "京东", "role": "后端实习", "period": "2024.08-11",
                        "bullets": ["处理异常数据"]}],
        "projects": [{"name": "图书平台", "role": "后端", "period": "2024",
                      "bullets": ["实现检索"], "tech": ["Java"]}],
        "education": [{"school": "某大学", "degree": "本科", "major": "计算机",
                       "period": "2022-2026", "honors": ["奖学金"]}],
        "suggestions": ["建议补充 Go 语言经历"],
    }
    contact = {"phone": "13800138000", "email": "z@example.com"}
    write_resume(tmp_path / "r.docx", "docx", resume, {"title": "后端"}, "张三",
                 profile_text="...", contact=contact)
    write_resume(tmp_path / "r.pdf", "pdf", resume, {"title": "后端"}, "张三",
                 profile_text="...", contact=contact)

    from docx import Document
    docx_text_parts = [p.text for p in Document(tmp_path / "r.docx").paragraphs]
    for table in Document(tmp_path / "r.docx").tables:
        for row in table.rows:
            for cell in row.cells:
                docx_text_parts.append(cell.text)
    docx_text = "\n".join(docx_text_parts)

    import pdfplumber
    with pdfplumber.open(tmp_path / "r.pdf") as pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)

    needles = ["张三", "京东", "图书平台", "某大学", "Java", "13800138000"]
    for needle in needles:
        assert needle in docx_text, f"docx 缺少：{needle}"
        assert needle in pdf_text, f"pdf 缺少：{needle}"
    # 投递版 PDF/DOCX 不包含「投递前建议」这类工作区提示
    assert "投递前建议" not in docx_text
    assert "投递前建议" not in pdf_text


def test_write_resume_packaged_project_sections(tmp_path):
    """项目「背景 / 职责 / 成果」在 Markdown 与 PDF 中都要渲染出来。"""
    resume = {
        "summary": "概述",
        "skills": ["Python"],
        "projects": [{
            "name": "文档助手",
            "background": "格式不统一",
            "responsibilities": ["实现语义切片"],
            "outcomes": ["支持四种格式"],
            "tech": ["Python"],
        }],
        "education": [], "experience": [], "suggestions": [],
    }
    contact = {"phone": "13800138000"}
    write_resume(tmp_path / "p.md", "md", resume, {}, "张三", contact=contact)
    markdown = (tmp_path / "p.md").read_text(encoding="utf-8")
    assert "背景：格式不统一" in markdown
    assert "成果：支持四种格式" in markdown

    write_resume(tmp_path / "p.pdf", "pdf", resume, {}, "张三", contact=contact)
    import pdfplumber
    with pdfplumber.open(tmp_path / "p.pdf") as pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "背景" in pdf_text and "成果" in pdf_text


def test_write_resume_skill_groups_render(tmp_path):
    resume = {
        "skills": [],
        "skill_groups": [{"label": "后端", "items": ["Python", "MySQL"]}],
    }
    write_resume(tmp_path / "s.md", "md", resume, {}, "张三")
    markdown = (tmp_path / "s.md").read_text(encoding="utf-8")
    assert "后端：Python、MySQL" in markdown

    write_resume(tmp_path / "s.pdf", "pdf", resume, {}, "张三")
    import pdfplumber
    with pdfplumber.open(tmp_path / "s.pdf") as pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "后端" in pdf_text
    assert "Python、MySQL" in pdf_text


def test_docx_uses_accent_border_section_styles(tmp_path):
    resume = {
        "summary": "概述", "skills": [],
        "skill_groups": [{"label": "后端", "items": ["Python"]}],
        "education": [{"school": "某大学", "degree": "本科"}],
    }
    path = tmp_path / "styled.docx"
    write_resume(path, "docx", resume, {"title": "后端"}, "张三",
                 layout={
                     "accent": "#0f766e", "accent_soft": "#ecfdf5",
                     "header_align": "left", "project_labels": True,
                 })
    from docx import Document
    xml = Document(path)._element.xml
    assert "0f766e".upper() in xml.upper()
    assert "w:left" in xml


def test_write_resume_renders_courses_in_pdf_and_docx(tmp_path):
    resume = {
        "summary": "", "skills": [],
        "courses": ["数据结构", "操作系统", "计算机网络"],
        "education": [{"school": "某大学", "degree": "本科",
                       "major": "计算机科学与技术"}],
    }
    write_resume(tmp_path / "c.pdf", "pdf", resume, {}, "张三")
    write_resume(tmp_path / "c.docx", "docx", resume, {}, "张三")
    import pdfplumber
    with pdfplumber.open(tmp_path / "c.pdf") as pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "主修课程" in pdf_text
    assert "数据结构、操作系统、计算机网络" in pdf_text

    from docx import Document
    doc = Document(tmp_path / "c.docx")
    text = "\n".join(p.text for p in doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                text += "\n" + cell.text
    assert "主修课程" in text
    assert "数据结构、操作系统、计算机网络" in text


def test_write_resume_rejects_unknown_format(tmp_path):
    import pytest

    with pytest.raises(ValueError):
        write_resume(tmp_path / "x.rtf", "rtf", EMPTY_RESUME, {})


def test_resume_text_is_bullet_capped_and_first_person_removed():
    """输出层兜底：bullet 不超过 100 字，正文不出现“我/本人”。"""
    assert _drop_first_person("我负责接口联调") == "负责接口联调"
    assert _drop_first_person("本人独立完成") == "个人独立完成"
    assert len(_shorten_text("很长的描述" * 40, 100)) <= 100
    assert not any(word in _drop_first_person("我负责完成本人工作")
                   for word in ("我", "本人"))
