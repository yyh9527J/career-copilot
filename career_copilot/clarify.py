"""澄清问题生成：识别 AI 不能替用户决定的字段，先问再生成。

两条路径：
1. 规则路径（无 LLM 也能用）：检查模板字段与用户背景/项目素材的覆盖情况；
2. LLM 路径：让模型判断哪些问题必须问，输出结构化问题清单。

用户预填答案（answers 参数）可跳过对应问题，不重复询问。
"""

from __future__ import annotations

import re

from career_copilot.config import Settings
from career_copilot.intent import parse_json_object
from career_copilot.prompts import CLARIFY_PROMPT
from career_copilot.utils import content_text

# 必须由本人提供的字段：AI 从代码/JD/模板中都推不出来
PERSONAL_FIELDS = {
    "姓名": "姓名", "电话": "电话", "手机": "电话", "邮箱": "邮箱",
    "微信": "微信", "地址": "地址", "联系方式": "联系方式",
    "求职意向": "求职意向", "意向岗位": "求职意向",
}

# 需要量化或主观判断的字段（自我评价和"做了什么"已改由 AI 生成，不再追问）
SUBJECTIVE_HINTS = ("个人贡献", "项目角色", "主要工作", "职责", "成果")

# ---------- 结构化字段（profile_fields）相关 ----------
# 字段 key -> 中文名，用于序列化与缺字段提示
FIELD_LABELS = {
    "name": "姓名", "phone": "电话", "email": "邮箱",
    "wechat": "微信", "homepage": "个人主页",
    "intended_role": "期望岗位", "intended_city": "期望城市",
    "intended_salary": "期望薪资", "availability": "到岗时间",
    "courses": "主修课程",
}

# 必填字段（结构化输入时精确校验；求职意向已移到搜索筛选，不在此校验）
REQUIRED_FIELDS = (
    ("name", "姓名"), ("phone", "电话"), ("email", "邮箱"),
)

EDUCATION_REQUIRED = (
    ("school", "学校"), ("degree", "学历"),
    ("major", "专业"), ("period", "就读时间"),
)

EXPERIENCE_REQUIRED = (
    ("company", "公司"), ("role", "职位"), ("period", "时间"),
)


def profile_fields_to_text(fields: dict | None) -> str:
    """把结构化字段序列化为可注入简历 prompt 的可读文本。

    与旧的大文本 profile 等价，但来源是结构化表单，字段明确、可追溯。
    """
    if not fields:
        return ""
    lines: list[str] = []

    contact = [f"{FIELD_LABELS[k]}：{fields[k]}" for k in
               ("name", "phone", "email", "wechat", "homepage") if fields.get(k)]
    if contact:
        lines.append("【联系信息】")
        lines.append(" | ".join(contact))

    intent = [
        f"{FIELD_LABELS[key]}：{fields[key]}"
        for key in ("intended_role", "intended_city", "intended_salary", "availability")
        if str(fields.get(key) or "").strip()
    ]
    if intent:
        lines.append("【求职意向】")
        lines.append(" | ".join(intent))

    education = fields.get("education") or []
    if education:
        lines.append("【教育背景】")
        for idx, edu in enumerate(education, 1):
            if not isinstance(edu, dict):
                continue
            parts = [f"{EDUCATION_REQUIRED[j][1]}：{edu.get(EDUCATION_REQUIRED[j][0], '')}"
                     for j in range(4) if edu.get(EDUCATION_REQUIRED[j][0])]
            extras: list[str] = []
            if edu.get("gpa"):
                extras.append(f"GPA/排名：{edu['gpa']}")
            honors = edu.get("honors")
            if honors:
                honors_list = honors if isinstance(honors, list) else [honors]
                extras.append("荣誉：" + "、".join(str(h) for h in honors_list if h))
            # 研究生专属字段
            if str(edu.get("degree") or "") in ("硕士", "博士"):
                if edu.get("research_direction"):
                    extras.append(f"研究方向：{edu['research_direction']}")
                if edu.get("advisor"):
                    extras.append(f"导师：{edu['advisor']}")
                if edu.get("lab"):
                    extras.append(f"实验室：{edu['lab']}")
                if edu.get("is_double_first"):
                    extras.append("双一流/985/211")
            line = f"{idx}. " + " | ".join(parts)
            if extras:
                line += " | " + " | ".join(extras)
            lines.append(line)

    course_values = fields.get("courses")
    if isinstance(course_values, str):
        course_values = [item for item in course_values.replace("，", "、").split("、")]
    if isinstance(course_values, list):
        courses = [str(item).strip() for item in course_values if str(item).strip()]
        if courses:
            if not education:
                lines.append("【教育背景】")
            lines.append("主修课程：" + "、".join(courses))

    # 技能由 AI 根据项目素材 + JD 生成，不从用户表单读取

    experience = fields.get("experience") or []
    if experience:
        lines.append("【实习/工作经历】")
        for idx, exp in enumerate(experience, 1):
            if not isinstance(exp, dict):
                continue
            head = " | ".join(f"{EXPERIENCE_REQUIRED[j][1]}：{exp.get(EXPERIENCE_REQUIRED[j][0], '')}"
                              for j in range(3) if exp.get(EXPERIENCE_REQUIRED[j][0]))
            desc = str(exp.get("description") or "").strip()
            lines.append(f"{idx}. {head}")
            if desc:
                lines.append(f"   做了什么：{desc}")

    self_eval = str(fields.get("self_evaluation") or "").strip()
    if self_eval:
        lines.append("【自我评价】")
        lines.append(self_eval)

    return "\n".join(lines)


def missing_required_fields(fields: dict | None) -> list[dict]:
    """精确判断结构化输入中缺失的必填字段，返回问题清单。

    取代旧的“关键词包含”判断：直接看字段是否为空字符串，
    研究生第二段教育缺哪字段也能定位到具体那一段。
    """
    if not fields:
        return []
    questions: list[dict] = []

    for key, label in REQUIRED_FIELDS:
        if not str(fields.get(key) or "").strip():
            questions.append(_normal_question(
                f"f_{key}", key, f"请提供你的{label}",
                "必填个人信息，AI 不能编造",
            ))

    for idx, edu in enumerate(fields.get("education") or [], 1):
        for key, label in EDUCATION_REQUIRED:
            if not str(edu.get(key) or "").strip():
                questions.append(_normal_question(
                    f"edu_{idx}_{key}", f"education_{idx}_{key}",
                    f"第 {idx} 段教育经历的{label}？",
                    "教育信息必填，AI 不能编造",
                ))

    # 经历：只有用户填了某段的部分内容但缺字段时才追问
    for idx, exp in enumerate(fields.get("experience") or [], 1):
        filled_any = any(str(exp.get(k) or "").strip() for k, _ in EXPERIENCE_REQUIRED)
        if filled_any:
            for key, label in EXPERIENCE_REQUIRED:
                if not str(exp.get(key) or "").strip():
                    questions.append(_normal_question(
                        f"exp_{idx}_{key}", f"experience_{idx}_{key}",
                        f"第 {idx} 段经历的{label}？",
                        "经历信息不完整",
                    ))

    return questions[:8]


def _normal_question(qid: str, field: str, question: str, reason: str,
                     suggested: str = "") -> dict:
    return {
        "id": qid,
        "field": field,
        "question": question,
        "reason": reason,
        "suggested_answer": suggested,
    }


def rule_questions(profile_text: str, template_fields: list[str],
                   projects: list[dict] | None = None,
                   answers: dict | None = None) -> list[dict]:
    """规则路径：只问模板要求但用户明显没提供的字段，以及项目个人贡献。"""
    answers = answers or {}
    projects = projects or []
    combined = profile_text or ""
    for project in projects:
        contribution = str(project.get("contribution") or "")
        if contribution:
            combined += "\n" + contribution

    questions: list[dict] = []
    asked_fields: set[str] = set()

    for index, field in enumerate(template_fields, 1):
        canonical = PERSONAL_FIELDS.get(field)
        if not canonical or canonical in asked_fields or canonical in answers:
            continue
        # 简单判断：用户背景里没有这个字段的关键词就问
        if canonical in combined:
            continue
        questions.append(_normal_question(
            f"q{len(questions) + 1}",
            canonical,
            f"请提供你的{canonical}",
            "这是个人身份或意向信息，AI 不能编造",
        ))
        asked_fields.add(canonical)

    for index, project in enumerate(projects, 1):
        field = f"contribution_{index}"
        if project.get("contribution") or answers.get(field):
            continue
        questions.append(_normal_question(
            f"q{len(questions) + 1}", field,
            f"在项目「{project.get('name') or index}」中，你本人负责了哪些模块或具体工作？",
            "代码只能证明项目做了什么，不能证明作者与个人贡献",
        ))

    return questions[:8]


def llm_questions(profile_text: str, job: dict, projects: list[dict],
                  template_text: str, llm, settings: Settings | None = None) -> list[dict]:
    """LLM 路径：让模型判断必须问的问题。"""
    settings = settings or Settings()
    from langchain_core.messages import HumanMessage

    projects_text = "\n\n".join(
        f"项目：{p.get('name', '')}\n技术栈：{', '.join(p.get('tech_stack', []))}\n"
        f"功能：{'; '.join(p.get('features', []))}"
        for p in projects
    )
    prompt = CLARIFY_PROMPT.format(
        job=str(job.get("title") or "") + " " + "；".join(job.get("requirements", [])[:6]),
        profile=profile_text[:6000],
        projects=projects_text[:4000],
        template=template_text[:3000],
    )
    response = llm.invoke([HumanMessage(content=prompt)])
    parsed = parse_json_object(response)
    questions = parsed.get("questions")
    if not isinstance(questions, list):
        return []
    result = []
    for item in questions[:8]:
        if not isinstance(item, dict):
            continue
        result.append(_normal_question(
            str(item.get("id") or f"q{len(result) + 1}"),
            str(item.get("field") or ""),
            str(item.get("question") or "").strip(),
            str(item.get("reason") or "").strip(),
            str(item.get("suggested_answer") or "").strip(),
        ))
    return [q for q in result if q["question"]]


def covered_project_names(attribution: dict | None,
                          projects: list[dict] | None = None) -> set[str]:
    """内容确认弹窗中已确认归属的项目名。

    点了「全是我做的」或写了描述的项目都算已确认；若 attribution 只带
    project_index（前端按顺序提交），用 projects 列表还原名称，避免名称
    不一致时同一个项目被重复追问。
    """
    covered: set[str] = set()
    projects = projects or []
    for item in (attribution or {}).get("projects") or []:
        if not isinstance(item, dict):
            continue
        if not (item.get("all_mine") or str(item.get("description") or "").strip()):
            continue
        name = str(item.get("name") or "").strip()
        if name:
            covered.add(name)
        index = item.get("project_index")
        if isinstance(index, int) and 0 <= index < len(projects):
            project_name = str(projects[index].get("name") or "").strip()
            if project_name:
                covered.add(project_name)
    return covered


_CONTRIBUTION_RE = re.compile(r"负责|贡献|做了哪些|承担|具体工作")
_METRIC_RE = re.compile(r"成果|指标|量化|提升|效果")
_PROJECT_EXPERIENCE_RE = re.compile(
    r"项目(?:经历|经验|开发经历)|是否有.{0,6}项目|提供项目|项目名称|项目简介"
)


def _question_intent(text: str) -> str:
    """区分「问归属/贡献」与「问量化成果」：前者可因确认而免问，后者仍需要数字。"""
    if _CONTRIBUTION_RE.search(text):
        return "contribution"
    if _METRIC_RE.search(text):
        return "metric"
    return ""


def _drop_covered_project_questions(questions: list[dict], projects: list[dict],
                                    covered: set[str]) -> list[dict]:
    """已确认归属的项目不再追问贡献；所有项目都确认时，泛化问法也丢弃。"""
    if not covered:
        return questions
    names = [str(project.get("name") or "").strip() for project in projects]
    all_covered = bool(names) and all(name and name in covered for name in names)
    kept: list[dict] = []
    for question in questions:
        text = str(question.get("question") or "")
        intent = _question_intent(text)
        if intent == "contribution" and any(name and name in text for name in covered):
            continue
        if all_covered and intent == "contribution" and "项目" in text:
            continue
        # 所有项目都已确认归属时，「你是否有项目经历 / 请提供项目名称」这类泛化追问也免掉
        if all_covered and _PROJECT_EXPERIENCE_RE.search(text):
            continue
        kept.append(question)
    return kept


def _dedupe_questions(questions: list[dict], projects: list[dict]) -> list[dict]:
    """同一项目、同一「贡献」意图只保留一条：LLM 与规则路径经常问重复问题。"""
    names = [str(project.get("name") or "").strip() for project in projects]
    seen: set[tuple[str, str]] = set()
    kept: list[dict] = []
    for question in questions:
        text = str(question.get("question") or "")
        intent = _question_intent(text)
        scope = next((name for name in names if name and name in text), "")
        if intent != "contribution" or not scope:
            kept.append(question)
            continue
        key = (scope, intent)
        if key in seen:
            continue
        seen.add(key)
        kept.append(question)
    return kept


def experience_confirmed(attribution: dict | None, profile_fields: dict | None,
                         answers: dict | None) -> bool:
    """实习/工作经历是否已经明确：弹窗描述过、表单填全过、或答过「无实习」。"""
    for item in (attribution or {}).get("experiences") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("description") or "").strip():
            return True
        selected = item.get("selected") or []
        if isinstance(selected, list) and any(str(value).strip() for value in selected):
            return True
    for exp in (profile_fields or {}).get("experience") or []:
        if all(str(exp.get(key) or "").strip() for key, _ in EXPERIENCE_REQUIRED):
            return True
    for value in (answers or {}).values():
        text = content_text(value)
        if "无实习" in text or "没有实习" in text or "暂无实习" in text:
            return True
    return False


def _question_already_covered(question: dict, projects: list[dict],
                              covered: set[str], exp_confirmed: bool) -> bool:
    """判断单个问题是否已被内容确认弹窗或已填表单覆盖。"""
    field = str(question.get("field") or "")
    text = str(question.get("question") or "")
    if field.startswith("contribution_"):
        suffix = field.rsplit("_", 1)[-1]
        if suffix.isdigit():
            index = int(suffix) - 1
            if 0 <= index < len(projects):
                name = str(projects[index].get("name") or "").strip()
                if name and name in covered:
                    return True
    if covered and re.search(r"负责|贡献|做了哪些|承担|参与|完成", text):
        if any(name and name in text for name in covered):
            return True
    if exp_confirmed and re.search(r"实习|工作经历", text):
        if not field.startswith(("exp_", "education_", "f_")):
            return True
    return False


def build_questions(profile_text: str, job: dict | None = None,
                    projects: list[dict] | None = None,
                    template_fields: list[str] | None = None,
                    template_text: str = "", llm=None,
                    answers: dict | None = None,
                    settings: Settings | None = None,
                    profile_fields: dict | None = None,
                    attribution: dict | None = None) -> list[dict]:
    """生成问题清单：优先 LLM，失败降级规则；已回答的字段不再询问。

    若传入 profile_fields（结构化表单），先用 missing_required_fields
    精确判断缺失的必填字段，再合并 LLM/规则路径的问题（按 field 去重）。
    attribution 是内容确认弹窗的结果：已确认归属的项目贡献、已描述过的
    经历，不再重复出现在问题清单里。
    """
    settings = settings or Settings()
    job = job or {}
    projects = projects or []
    template_fields = template_fields or []
    answers = answers or {}

    questions: list[dict] = []
    # 结构化输入：精确缺字段判断，优先于关键词包含路径
    structured = missing_required_fields(profile_fields) if profile_fields else []
    if structured:
        questions = list(structured)

    if llm is not None and len(questions) < 8:
        try:
            llm_qs = llm_questions(profile_text, job, projects, template_text, llm, settings)
        except Exception:  # noqa: BLE001 - 失败降级规则
            llm_qs = []
        existing_keys = {q["field"] or q["question"] for q in questions}
        for q in llm_qs:
            # LLM 经常不填 field，此时用问题文本作为去重键，避免只保留第一条
            key = q["field"] or q["question"]
            if key not in existing_keys and len(questions) < 8:
                questions.append(q)
                existing_keys.add(key)

    existing_fields = {q["field"] for q in questions}
    for question in rule_questions(profile_text, template_fields, projects, answers):
        if question["field"] not in existing_fields and len(questions) < 8:
            questions.append(question)
            existing_fields.add(question["field"])

    # 过滤已回答项：按 field 或 id 匹配
    pending = [
        q for q in questions
        if q["field"] not in answers and q["id"] not in answers
        and not (q["field"].startswith("contribution_")
                 and answers.get(q["field"]))
    ]
    # 过滤内容确认弹窗已覆盖的问题：项目贡献与实习经历不重复追问
    covered = covered_project_names(attribution, projects)
    exp_confirmed = experience_confirmed(attribution, profile_fields, answers)
    pending = [
        q for q in pending
        if not _question_already_covered(q, projects, covered, exp_confirmed)
    ]
    # 再按「项目 + 贡献意图」兜底：已确认的项目一律不再问，LLM 与规则的重复问法只留一条
    pending = _drop_covered_project_questions(pending, projects, covered)
    pending = _dedupe_questions(pending, projects)
    return pending[:8]


def answers_to_text(answers: dict) -> str:
    """把用户回答转成可注入简历素材的文本。"""
    if not answers:
        return ""
    lines = ["【用户补充信息（本人确认，可写入简历）】"]
    for key, value in answers.items():
        text = content_text(value).strip()
        if text:
            lines.append(f"- {key}：{text}")
    return "\n".join(lines)


__all__ = [
    "answers_to_text",
    "build_questions",
    "covered_project_names",
    "experience_confirmed",
    "missing_required_fields",
    "profile_fields_to_text",
    "rule_questions",
]
