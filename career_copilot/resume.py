"""简历生成：LLM 按用户真实背景 + 目标 JD 产出结构化简历。

防御幻觉的三道闸门：
1. 提示词明确"只能使用事实清单"；
2. 生成后清洗客观实体、技能与数字，无法从素材核验的内容会被移除；
3. suggestions 与正文分离，缺失技能只进建议，不进简历；失败原因通过 warnings 暴露。
"""

from __future__ import annotations

import re
import time

from career_copilot.clarify import answers_to_text
from career_copilot.company_tags import company_tag
from career_copilot.courses import courses_from_request
from career_copilot.highlights import attribution_to_text, highlights_to_text
from career_copilot.intent import parse_json_object
from career_copilot.project import project_profile_to_text
from career_copilot.prompts import (
    EXPERIENCE_DETAIL_PROMPT,
    PROJECT_DETAIL_PROMPT,
    RESUME_PROMPT,
)
from career_copilot.resume_knowledge import (
    example_titles,
    load_resume_knowledge,
    select_example_texts,
)
from career_copilot.resume_quality import audit_resume
from career_copilot.retrieval import rank_project_profiles
from career_copilot.rule_library import (
    build_rule_context,
    load_rule_library,
    rules_to_text,
    select_rules,
)
from career_copilot.sections import sections_from_request
from career_copilot.style_profiles import (
    profile_layout,
    select_style_profile,
    style_to_text,
)
from career_copilot.trusted_sites import valid_url
from career_copilot.utils import content_text
from career_copilot.zero_experience import (
    merge_into_resume as merge_zero_experience,
)
from career_copilot.zero_experience import (
    to_text as zero_experience_to_text,
)

PACKAGING_NOTICE = (
    "本简历已按包装细则进行表达强化，职责与成果的表述可能比你提供的原始描述更突出；"
    "内容真实性请自行核对，投递前请确认每一句都能由你本人负责。"
)
EMPTY_RESUME = {
    "summary": "",
    "self_evaluation": "",
    "skills": [],
    "skill_groups": [],
    "experience": [],
    "projects": [],
    "education": [],
    "courses": [],
    "extra_sections": [],
    "awards": [],
    "suggestions": [],
    "warnings": [],
    "notice": "",
}
NUMBER_RE = re.compile(r"(?<![A-Za-z])\d+(?:\.\d+)?%?")
_GENERIC_NAME_RE = re.compile(r"(平台|系统|网站|后端|前端|服务|项目|应用|app|web)", re.IGNORECASE)
_CODE_REF_RE = re.compile(
    r"[A-Za-z0-9_./\\-]+\.(?:py|java|go|rs|cpp|cc|cs|sql|kt)\b", re.IGNORECASE
)
PROJECT_SIMILARITY_THRESHOLD = 0.45


def _as_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _extract_usage(response) -> dict:
    """兼容 OpenAI / DeepSeek / LangChain 的 usage 字段，取不到时返回 0。"""
    prompt_tokens = completion_tokens = total_tokens = 0
    cache_hit_tokens = cache_miss_tokens = 0
    metadata = getattr(response, "response_metadata", None)
    if isinstance(metadata, dict):
        usage = metadata.get("token_usage") or metadata.get("usage") or {}
        if isinstance(usage, dict):
            prompt_tokens = _as_int(usage.get("prompt_tokens") or usage.get("input_tokens"))
            completion_tokens = _as_int(
                usage.get("completion_tokens") or usage.get("output_tokens")
            )
            total_tokens = _as_int(usage.get("total_tokens"))
            cache_hit_tokens = _as_int(
                usage.get("prompt_cache_hit_tokens")
                or usage.get("cache_read_input_tokens")
            )
            cache_miss_tokens = _as_int(
                usage.get("prompt_cache_miss_tokens")
                or usage.get("cache_creation_input_tokens")
            )
    usage_metadata = getattr(response, "usage_metadata", None)
    if isinstance(usage_metadata, dict):
        prompt_tokens = _as_int(usage_metadata.get("input_tokens")) or prompt_tokens
        completion_tokens = _as_int(usage_metadata.get("output_tokens")) or completion_tokens
        total_tokens = _as_int(usage_metadata.get("total_tokens")) or total_tokens
        details = usage_metadata.get("input_token_details") or {}
        if isinstance(details, dict):
            cache_hit_tokens = _as_int(details.get("cache_read")) or cache_hit_tokens
    if not total_tokens:
        total_tokens = prompt_tokens + completion_tokens
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cache_hit_tokens": cache_hit_tokens,
        "cache_miss_tokens": cache_miss_tokens,
    }


def _strip_code_refs(text: str) -> str:
    """删掉简历正文里不该出现的文件名/代码路径（保留 Node.js 这类技术名）。"""
    cleaned = _CODE_REF_RE.sub("", str(text or ""))
    cleaned = re.sub(r"[（(]\s*[)）]", "", cleaned)
    # 去掉文件名后可能留下「在 中」这类夹空格，中文之间的空格一并清理
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip(" ，,；;：:、")


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"[^\u4e00-\u9fffa-zA-Z0-9]", "", str(text or "")).lower()
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def _dedupe_bullets(bullets: list[str]) -> list[str]:
    """去掉语义高度重复的 bullet（短文本双字重合度 ≥ 60% 视为重复）。"""
    kept: list[str] = []
    gram_sets: list[set[str]] = []
    for bullet in bullets:
        grams = _bigrams(bullet)
        duplicate = False
        for previous in gram_sets:
            if not grams or not previous:
                continue
            smaller = grams if len(grams) <= len(previous) else previous
            if len(grams & previous) / max(1, len(smaller)) >= 0.6:
                duplicate = True
                break
        if not duplicate:
            kept.append(bullet)
            gram_sets.append(grams)
    return kept


def _norm_name(value: str) -> str:
    """归一化名称用于判重：去掉通用词、标点、空格后比较。"""
    text = _GENERIC_NAME_RE.sub("", str(value or "").lower())
    return re.sub(r"[\s\-_·.（）()]+", "", text)


def _merge_experience_into_projects(resume: dict) -> dict:
    """同一项目既出现在经历又出现在项目时，合并到项目经历，避免简历重复。

    判定依据：经历的公司名与项目名归一化后互相包含（如「校园二手书」与
    「校园二手书平台后端」）。合并时保留项目骨架，吸收经历的 bullets/角色/时间。
    """
    experiences = resume.get("experience") or []
    projects = resume.get("projects") or []
    if not experiences or not projects:
        return resume
    remaining = []
    for exp in experiences:
        # 已经按「背景/职责/成果」展开的经历不再合并，避免把整段内容压扁成 bullets
        if exp.get("responsibilities") or exp.get("outcomes") or exp.get("background"):
            remaining.append(exp)
            continue
        company = _norm_name(exp.get("company"))
        matched = None
        if len(company) >= 2:
            for project in projects:
                proj_name = _norm_name(project.get("name"))
                if proj_name and min(len(company), len(proj_name)) >= 2 and (
                    company in proj_name or proj_name in company
                ):
                    matched = project
                    break
        if matched is None:
            remaining.append(exp)
            continue
        bullets = list(matched.get("bullets") or [])
        seen = {str(b).strip() for b in bullets}
        for bullet in exp.get("bullets") or []:
            text = str(bullet).strip()
            if text and text not in seen:
                bullets.append(text)
                seen.add(text)
        matched["bullets"] = _dedupe_bullets(bullets)[:4]
        for key in ("role", "period"):
            if not matched.get(key) and exp.get(key):
                matched[key] = exp[key]
    resume["experience"] = remaining
    return resume


def _dedupe_across_projects(projects: list[dict]) -> None:
    """跨项目去掉高度重复的 bullet，避免多个项目像同一套模板。"""
    seen: list[set[str]] = []
    for project in projects:
        bullets = [str(bullet).strip() for bullet in project.get("bullets") or []
                   if str(bullet).strip()]
        kept: list[str] = []
        for bullet in bullets:
            grams = _bigrams(bullet)
            duplicate = False
            for previous in seen:
                if not grams or not previous:
                    continue
                smaller = min(len(grams), len(previous))
                if smaller and len(grams & previous) / smaller >= 0.7:
                    duplicate = True
                    break
            if duplicate:
                continue
            kept.append(bullet)
            seen.append(grams)
        if bullets and not kept:
            kept = [bullets[0]]
            seen.append(_bigrams(bullets[0]))
        project["bullets"] = kept


def _project_similarity(first: dict, second: dict) -> float:
    left = " ".join(first.get("bullets") or [])
    right = " ".join(second.get("bullets") or [])
    left_grams = _bigrams(left)
    right_grams = _bigrams(right)
    if len(left_grams) < 8 or len(right_grams) < 8:
        return 0.0
    return len(left_grams & right_grams) / max(1, len(left_grams | right_grams))


def _project_differentiation_warnings(projects: list[dict]) -> list[str]:
    warnings: list[str] = []
    for index, first in enumerate(projects):
        for second in projects[index + 1:]:
            if _project_similarity(first, second) < PROJECT_SIMILARITY_THRESHOLD:
                continue
            warnings.append(
                f"项目「{first.get('name') or '未命名'}」与"
                f"「{second.get('name') or '未命名'}」的描述相似度较高，"
                "建议突出场景、技术难点或个人角色的差异。"
            )
    return warnings



def _empty_resume(warning: str = "") -> dict:
    return {
        key: (list(value) if isinstance(value, list) else value)
        for key, value in EMPTY_RESUME.items()
    } | {"warnings": [warning] if warning else []}


def _fact_in_source(value: str, source: str) -> bool:
    value = value.strip()
    if not value:
        return True
    if re.fullmatch(r"[A-Za-z0-9+#.\- ]+", value):
        return bool(re.search(
            rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])",
            source, flags=re.IGNORECASE,
        ))
    return value.casefold() in source.casefold()


_ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#.]{1,}")


def _ascii_tokens_grounded(text: str, source_text: str) -> bool:
    """英文技术名/组织名必须能在素材中找到；纯中文描述放行。"""
    tokens = [token for token in _ASCII_TOKEN_RE.findall(text) if len(token) >= 3]
    return all(_fact_in_source(token, source_text) for token in tokens)


def _clean_link(value, source_text: str) -> str:
    """项目链接只接受素材中出现过的 http(s) 地址，防止编造或 javascript: 注入。"""
    link = str(value or "").strip()
    if not valid_url(link):
        return ""
    if source_text and link not in source_text:
        return ""
    return link


def _clean_skill_groups(value, source_text: str) -> list[dict]:
    """清洗技能分组：数字必须可核验，英文技术名必须在素材中出现。"""
    if not isinstance(value, list):
        return []
    source_numbers = set(NUMBER_RE.findall(source_text))
    groups: list[dict] = []
    for raw in value[:4]:
        if not isinstance(raw, dict):
            continue
        label = str(raw.get("label") or "").strip()[:20]
        items = raw.get("items")
        if isinstance(items, str):
            items = [items]
        if not label or not isinstance(items, list):
            continue
        cleaned: list[str] = []
        for item in items[:5]:
            text = _strip_code_refs(str(item or "").strip())
            if not text:
                continue
            if source_numbers and (set(NUMBER_RE.findall(text)) - source_numbers):
                continue
            if not _ascii_tokens_grounded(text, source_text):
                continue
            cleaned.append(text)
        if cleaned:
            groups.append({"label": label, "items": cleaned[:4]})
    return groups[:4]


_LOW_VALUE_DETAIL_MARKERS = (
    "字符", "重叠", "最多展示", "保留最近", "默认块", "默认保留",
    "上限", "阈值", "超时", "重试", "线程数", "行数", "条对话",
)
_HIGH_VALUE_DETAIL_MARKERS = (
    "耗时", "延迟", "吞吐", "qps", "准确率", "覆盖率", "转化率", "成本",
    "用户", "调用量", "可用性", "故障", "效率", "营收", "规模", "并发",
)


def _is_low_value_detail(text: str) -> bool:
    """配置参数不是业务成果；没有业务/性能指标时，不把它写进简历。"""
    lowered = str(text or "").lower()
    return (
        any(marker in lowered for marker in _LOW_VALUE_DETAIL_MARKERS)
        and not any(marker in lowered for marker in _HIGH_VALUE_DETAIL_MARKERS)
    )


def _drop_first_person(text: str) -> str:
    """简历默认省略主语；去掉开头“我”和正文中的“本人”。"""
    value = str(text or "").strip()
    value = value.replace("本人", "个人")
    value = re.sub(r"^\s*我(?:也|还|在|主要)?", "", value)
    return value.strip()


def _strip_low_value_resume(resume: dict) -> dict:
    for section in ("experience", "projects"):
        for item in resume.get(section) or []:
            for key in ("responsibilities", "outcomes", "bullets"):
                if item.get(key):
                    item[key] = [
                        _shorten_text(_drop_first_person(text), 100)
                        for text in item[key]
                        if not _is_low_value_detail(text)
                    ]
    for key in ("summary", "self_evaluation"):
        if resume.get(key):
            resume[key] = _drop_first_person(resume[key])
    return resume


def _shorten_text(text: str, limit: int = 120) -> str:
    """把过长的 bullet 收到 1-2 行，优先在中文标点处截断。"""
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    candidate = value[: max(1, limit - 1)]
    cut = max(candidate.rfind(char) for char in "，。；、")
    if cut >= limit // 2:
        candidate = candidate[:cut]
    candidate = candidate.rstrip("，、； ")
    return candidate + "。"


def _similar_text(left: str, right: str) -> float:
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / max(1, min(len(a), len(b)))


def _dedupe_outcomes(responsibilities: list[str],
                     outcomes: list[str]) -> list[str]:
    """成果只保留职责之外的新信息，避免“职责换个说法再写一遍”。"""
    kept: list[str] = []
    for item in outcomes:
        if any(_similar_text(item, duty) >= 0.45 for duty in responsibilities):
            continue
        if any(_similar_text(item, existing) >= 0.75 for existing in kept):
            continue
        kept.append(item)
    return kept[:2]


def _clean_resume(data: dict, source_text: str = "") -> dict:
    warnings: list[str] = []
    rejected_count = 0
    source_numbers = set(NUMBER_RE.findall(source_text))

    def valid_text(value, check_fact: bool = False, check_numbers: bool = False) -> str:
        nonlocal rejected_count
        text = str(value or "").strip()
        if not text:
            return ""
        if check_fact and source_text and not _fact_in_source(text, source_text):
            rejected_count += 1
            return ""
        if check_numbers and source_text and (
            set(NUMBER_RE.findall(text)) - source_numbers
        ):
            rejected_count += 1
            return ""
        return text

    def string_list(value, check_fact: bool = False,
                    check_numbers: bool = False) -> list[str]:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [
            text for item in value[:12]
            if (text := valid_text(item, check_fact, check_numbers))
        ]

    result = _empty_resume()
    result["summary"] = _strip_code_refs(valid_text(data.get("summary"), check_numbers=True))
    result["self_evaluation"] = _strip_code_refs(
        valid_text(data.get("self_evaluation"), check_numbers=True)
    )
    result["skills"] = string_list(data.get("skills"), check_fact=True)
    result["skill_groups"] = _clean_skill_groups(data.get("skill_groups"), source_text)
    result["courses"] = [
        _strip_code_refs(text)
        for text in string_list(data.get("courses"), check_fact=True)
    ][:12]
    result["extra_sections"] = []
    for item in data.get("extra_sections") or []:
        if not isinstance(item, dict):
            continue
        title = valid_text(item.get("title"))
        items = [
            _strip_code_refs(text)
            for text in string_list(item.get("items"), check_fact=True)
        ][:12]
        if title and items:
            result["extra_sections"].append({"title": title[:20], "items": items})
    result["suggestions"] = string_list(data.get("suggestions"))
    result["awards"] = [
        _strip_code_refs(text)
        for text in string_list(data.get("awards"), check_numbers=True)
        if _ascii_tokens_grounded(text, source_text)
    ][:8]

    for section, keys in (
        ("experience", ("company", "role", "period", "background", "bullets",
                        "responsibilities", "outcomes", "tech")),
        ("projects", ("name", "role", "period", "link", "background", "bullets",
                      "responsibilities", "outcomes", "tech")),
        ("education", ("school", "degree", "major", "period", "honors")),
    ):
        values = data.get(section)
        if not isinstance(values, list):
            continue
        for item in values[:12]:
            if not isinstance(item, dict):
                continue
            cleaned = {}
            for key in keys:
                if key == "bullets":
                    cleaned[key] = [
                        _shorten_text(_strip_code_refs(text), 100)
                        for text in string_list(item.get(key), check_numbers=True)
                    ]
                    cleaned[key] = _dedupe_bullets(cleaned[key])
                elif key in ("responsibilities", "outcomes"):
                    limit = (4 if section == "experience" else 4) \
                        if key == "responsibilities" else 2
                    cleaned[key] = _dedupe_bullets([
                        _shorten_text(_strip_code_refs(text), 100)
                        for text in string_list(item.get(key), check_numbers=True)
                    ])[:limit]
                elif key == "background":
                    cleaned[key] = _shorten_text(_strip_code_refs(
                        valid_text(item.get(key), check_numbers=True)
                    ), 200)
                elif key == "link":
                    cleaned[key] = _clean_link(item.get(key), source_text)
                elif key == "honors":
                    cleaned[key] = string_list(
                        item.get(key), check_fact=True, check_numbers=True
                    )
                elif key == "tech":
                    cleaned[key] = string_list(item.get(key), check_fact=True)
                else:
                    cleaned[key] = valid_text(item.get(key), check_fact=True)
            if section in ("experience", "projects"):
                for key in ("responsibilities", "outcomes"):
                    if cleaned.get(key):
                        cleaned[key] = [
                            text for text in cleaned[key]
                            if not _is_low_value_detail(text)
                        ]
                cleaned["outcomes"] = _dedupe_outcomes(
                    cleaned.get("responsibilities") or [],
                    cleaned.get("outcomes") or [],
                )
            identity_key = {"experience": "company", "projects": "name", "education": "school"}[section]
            if item.get(identity_key) and not cleaned.get(identity_key):
                continue
            if any(value for value in cleaned.values()):
                result[section].append(cleaned)

    if rejected_count:
        warnings.append("已过滤无法从用户素材核验的客观信息、技能或数字，请补充真实经历后重试。")
    result = _merge_experience_into_projects(result)
    _dedupe_across_projects(result["projects"])
    warnings.extend(_project_differentiation_warnings(result["projects"]))
    result["warnings"] = list(dict.fromkeys(warnings))
    return result


def _match_confirmed_project(item: dict, projects: list[dict]) -> dict | None:
    """按名称或 project_index 找到归属确认对应的项目画像。"""
    name = str(item.get("name") or "").strip()
    if name:
        for project in projects:
            project_name = str(project.get("name") or "").strip()
            if not project_name:
                continue
            if name == project_name:
                return project
            if _norm_name(name) and _norm_name(name) == _norm_name(project_name):
                return project
    index = item.get("project_index")
    if isinstance(index, int) and 0 <= index < len(projects):
        return projects[index]
    return None


def _confirmed_projects(attribution: dict | None,
                        projects: list[dict] | None) -> list[tuple[dict, str]]:
    """归属确认中「全是我做的」或写了解释的项目，返回 (项目画像, 用户描述)。"""
    projects = [project for project in (projects or []) if isinstance(project, dict)]
    confirmed: list[tuple[dict, str]] = []
    for item in (attribution or {}).get("projects") or []:
        if not isinstance(item, dict):
            continue
        description = str(item.get("description") or "").strip()
        if not (item.get("all_mine") or description):
            continue
        project = _match_confirmed_project(item, projects)
        if project is not None:
            confirmed.append((project, description))
    return confirmed


def _ensure_confirmed_projects(resume: dict, projects: list[dict] | None,
                               attribution: dict | None) -> dict:
    """用户确认「全是我做的」后，保证该项目出现在 projects 里。

    模型偶尔会因为缺时间/角色而省略项目；这里用代码工作点（其次功能）补一条，
    内容全部来自项目素材，不引入新事实。
    """
    confirmed = _confirmed_projects(attribution, projects)
    if not confirmed:
        return resume
    entries = list(resume.get("projects") or [])
    existing = [
        _norm_name(entry.get("name"))
        for entry in entries
        if isinstance(entry, dict) and _norm_name(entry.get("name"))
    ]
    added: list[str] = []
    for project, description in confirmed:
        name = str(project.get("name") or "").strip()
        if not name:
            continue
        normalized = _norm_name(name)
        if normalized and any(normalized in item or item in normalized for item in existing):
            continue
        bullets = [
            _strip_code_refs(str(point.get("summary") or ""))
            for point in project.get("code_points") or []
            if isinstance(point, dict) and str(point.get("summary") or "").strip()
        ]
        if not bullets:
            bullets = [
                _strip_code_refs(str(feature))
                for feature in project.get("features") or []
                if str(feature).strip()
            ]
        if description:
            bullets.insert(0, _strip_code_refs(description))
        bullets = _dedupe_bullets([bullet for bullet in bullets if bullet])[:4]
        if not bullets:
            continue
        tech = [
            str(item).strip() for item in project.get("tech_stack") or []
            if str(item).strip()
        ][:8]
        entries.append({
            "name": name,
            "role": "",
            "period": "",
            "link": _clean_link(project.get("source_url") or "", ""),
            "bullets": bullets,
            "tech": tech,
        })
        if normalized:
            existing.append(normalized)
        added.append(name)
    if not added:
        return resume
    resume["projects"] = entries
    resume = _merge_experience_into_projects(resume)
    _dedupe_across_projects(resume["projects"])
    warnings = list(resume.get("warnings") or [])
    warnings.append(
        "已按你确认的归属，从项目代码工作点补全项目经历："
        + "、".join(dict.fromkeys(added)) + "；请核对措辞。"
    )
    resume["warnings"] = list(dict.fromkeys(warnings))
    return resume


def _profile_experience_facts(profile_text: str,
                              profile_fields: dict | None) -> list[dict]:
    """从结构化档案或文本档案提取经历身份字段，用于补齐生成结果。"""
    facts: list[dict] = []
    for item in (profile_fields or {}).get("experience") or []:
        if not isinstance(item, dict):
            continue
        fact = {
            "company": _text_field(item.get("company")),
            "role": _text_field(item.get("role") or item.get("position")),
            "period": _text_field(item.get("period") or item.get("time")),
        }
        if fact["company"] or fact["role"]:
            facts.append(fact)
    if facts:
        return facts

    labels = {"公司": "company", "职位": "role", "岗位": "role", "时间": "period"}
    for line in str(profile_text or "").splitlines():
        if "公司：" not in line and "公司:" not in line:
            continue
        fact = {"company": "", "role": "", "period": ""}
        for part in re.split(r"[|｜]", line):
            match = re.search(r"(公司|职位|岗位|时间)\s*[:：]\s*(.+?)\s*$", part)
            if match:
                fact[labels[match.group(1)]] = match.group(2).strip()
        if fact["company"] or fact["role"]:
            facts.append(fact)
    return facts


def _text_field(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _identity_key(value: str) -> str:
    return re.sub(r"[\s\-_·.（）()]+", "", str(value or "").casefold())


def _fill_experience_identity(resume: dict, profile_text: str,
                               profile_fields: dict | None) -> None:
    """模型偶尔丢职位/时间；只从用户档案回填，不用目标岗位臆造。"""
    facts = _profile_experience_facts(profile_text, profile_fields)
    entries = [item for item in resume.get("experience") or [] if isinstance(item, dict)]
    if not facts or not entries:
        return
    for entry in entries:
        company_key = _identity_key(entry.get("company"))
        role_key = _identity_key(entry.get("role"))
        for fact in facts:
            fact_company = _identity_key(fact["company"])
            fact_role = _identity_key(fact["role"])
            same_company = company_key and fact_company and (
                company_key == fact_company
                or company_key in fact_company or fact_company in company_key
            )
            same_role = role_key and fact_role and role_key == fact_role
            if same_company or same_role:
                for key in ("company", "role", "period"):
                    if not _text_field(entry.get(key)) and fact[key]:
                        entry[key] = fact[key]
                break


def _project_entry_from_profile(profile: dict) -> dict | None:
    name = _text_field(profile.get("name"))
    if not name:
        return None
    link = _text_field(profile.get("source_url"))
    if not valid_url(link):
        link = ""
    bullets = [
        _strip_code_refs(str(item).strip())
        for item in (profile.get("features") or [])
        if str(item).strip()
    ][:4]
    for point in profile.get("code_points") or []:
        if isinstance(point, dict) and str(point.get("summary") or "").strip():
            bullets.append(_strip_code_refs(str(point["summary"])))
        if len(bullets) >= 4:
            break
    return {
        "name": name,
        "role": _text_field(profile.get("role")),
        "period": _text_field(profile.get("period")),
        "link": link,
        "background": _text_field(profile.get("one_liner") or profile.get("background")),
        "responsibilities": list(dict.fromkeys(bullets)),
        "outcomes": [
            str(item).strip() for item in profile.get("metrics") or []
            if str(item).strip()
        ][:2],
        "tech": [str(item).strip() for item in profile.get("tech_stack") or []
                 if str(item).strip()],
        "bullets": [],
    }


def _ensure_resume_completeness(resume: dict, profile_text: str,
                                profile_fields: dict | None,
                                relevant_projects: list[dict]) -> dict:
    """补齐丢失的身份字段，并保留至少 2 个相关项目。

    只使用用户档案/项目画像中的事实；项目不足 2 个时不硬凑，避免为凑数编造。
    """
    _fill_experience_identity(resume, profile_text, profile_fields)

    entries = [item for item in resume.get("projects") or [] if isinstance(item, dict)]
    existing = {_norm_name(item.get("name")) for item in entries if _norm_name(item.get("name"))}
    for profile in relevant_projects:
        if len(entries) >= 2:
            break
        if not isinstance(profile, dict):
            continue
        name = _text_field(profile.get("name"))
        if not name or _find_project_entry(entries, name) is not None:
            continue
        normalized = _norm_name(name)
        if normalized and any(
            normalized in item or item in normalized
            for item in existing if item
        ):
            continue
        if any(_similar_text(name, str(item.get("name") or "")) >= 0.6 for item in entries):
            continue
        entry = _project_entry_from_profile(profile)
        if entry:
            entries.append(entry)
            if normalized:
                existing.add(normalized)
    resume["projects"] = entries
    return resume


def _zero_experience_guidance(resume: dict, profile_fields: dict | None,
                              jd: dict | None) -> dict:
    """三无学生兜底：不编经历，给出可执行的最小补强计划。"""
    if resume.get("experience") or resume.get("projects"):
        return resume
    jd = jd or {}
    skills = [
        str(item).strip() for item in jd.get("skills") or [] if str(item).strip()
    ][:2]
    skill_text = "/".join(skills) if skills else "目标岗位要求的 1-2 个硬技能"
    suggestions = list(resume.get("suggestions") or [])
    additions = [
        f"你目前没有实习/项目记录：建议先用 1-2 周做一个目标岗位最小项目，"
        f"至少用上 {skill_text} 中的 1 项，产出可访问 Demo、README 或数据报告。",
        "把课程设计、实验、大作业按「问题 → 方案 → 技术 → 结果」写成项目经历；"
        "没有数字就写人数、次数、周期、覆盖面、产出物。",
        "社团、志愿、兼职按可迁移能力整理：协调人数、活动规模、异常处理、服务人次；不要只写身份标签。",
        "不要虚构实习、项目或证书；无证书不是硬伤，先补岗位硬技能与一个小项目。",
    ]
    for item in additions:
        if item not in suggestions:
            suggestions.append(item)
    resume["suggestions"] = suggestions[:10]
    warnings = list(resume.get("warnings") or [])
    message = (
        "当前没有实习/项目记录：正文只写教育、技能与自我评价，"
        "未编造经历；已附 1-2 周最小补强计划，建议先补一个目标岗位小项目再投。"
    )
    if message not in warnings:
        warnings.append(message)
    resume["warnings"] = list(dict.fromkeys(warnings))
    return resume


def _fallback_summary(profile_fields: dict | None, resume: dict) -> str:
    """模型没写职业概述时的规则兜底：只用档案与已生成内容里的事实。"""
    fields = profile_fields or {}
    education = fields.get("education") or []
    edu = education[0] if education and isinstance(education[0], dict) else {}
    degree = str(edu.get("degree") or "").strip()
    major = str(edu.get("major") or "").strip()
    period = str(edu.get("period") or "")
    year = ""
    match = re.search(
        r"(20\d{2})\s*[.\-/年]?\s*\d{0,2}\s*[-~至到—]\s*(20\d{2})", period
    )
    if match:
        year = match.group(2)
    if year and major and degree:
        head = f"{year} 届{major}专业{degree}" + ("在读" if degree in {"本科", "大专"} else "")
    else:
        head = (f"{major}专业" if major else "") + degree
    skills = [
        str(item).strip() for item in resume.get("skills") or [] if str(item).strip()
    ][:4]
    projects = [
        str(item.get("name") or "").strip()
        for item in resume.get("projects") or []
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ][:2]
    parts: list[str] = []
    if head:
        parts.append(head)
    if skills:
        parts.append("具备 " + "、".join(skills) + " 的项目实践")
    if projects:
        parts.append("完成 " + "、".join(projects) + " 等项目")
    return "，".join(parts) + "。" if parts else ""


def _clean_project_detail(data: dict, project: dict, source: str) -> dict | None:
    """清洗单项目包装结果：数字必须能在素材中核验，技术名必须有依据。"""
    if not isinstance(data, dict):
        return None
    source_numbers = set(NUMBER_RE.findall(source))

    def text(value) -> str:
        cleaned = _strip_code_refs(str(value or "").strip())
        if not cleaned:
            return ""
        if source_numbers and (set(NUMBER_RE.findall(cleaned)) - source_numbers):
            return ""
        return cleaned

    def items(key: str, limit: int) -> list[str]:
        value = data.get(key)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        cleaned = [_shorten_text(item, 100)
                   for item in (text(raw) for raw in value) if item]
        return _dedupe_bullets(cleaned)[:limit]

    name = text(data.get("name")) or str(project.get("name") or "").strip()
    if not name:
        return None
    detail = {
        "name": name,
        "role": text(data.get("role")),
        "period": text(data.get("period")),
        "link": _clean_link(project.get("source_url") or "", source),
        "background": _shorten_text(text(data.get("background")), 200),
        "responsibilities": items("responsibilities", 4),
        "outcomes": items("outcomes", 2),
        "tech": [
            str(item).strip()
            for item in data.get("tech") or []
            if str(item).strip() and _fact_in_source(str(item), source)
        ][:8],
        "bullets": [],
    }
    detail["outcomes"] = _dedupe_outcomes(
        detail["responsibilities"], detail["outcomes"]
    )
    if not (detail["background"] or detail["responsibilities"] or detail["outcomes"]):
        return None
    return detail


def _project_detail(project: dict, description: str, jd: dict, profile_text: str,
                    rules_text: str, packaging_text: str, llm,
                    extra_notes: str = "") -> dict | None:
    """对单个已确认项目做一次聚焦包装，产出 background / responsibilities / outcomes。"""
    prompt = PROJECT_DETAIL_PROMPT.format(
        job=format_jd_for_prompt(jd),
        project=project_profile_to_text(project, confirmed=True)[:4000],
        profile=(profile_text or "")[:3000],
        attribution=description or "用户已确认该项目全部由本人完成",
        packaging=(packaging_text or "（未配置包装心法）")[:1600],
        rules=(rules_text or "（未配置可执行规则）")[:2600],
        extra_notes=(extra_notes or "（无）")[:2000],
    )
    try:
        from langchain_core.messages import HumanMessage

        response = llm.invoke([HumanMessage(content=prompt)])
        parsed = parse_json_object(response)
    except Exception:  # noqa: BLE001 - 单项目补强失败不影响主简历
        return None
    if not parsed:
        return None
    source = "\n".join(
        (profile_text or "", project_profile_to_text(project, confirmed=True), description)
    )
    return _clean_project_detail(parsed, project, source)


def _find_project_entry(entries: list[dict], name: str) -> dict | None:
    normalized = _norm_name(name)
    if not normalized:
        return None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_name = _norm_name(entry.get("name"))
        if not entry_name:
            continue
        if normalized == entry_name or normalized in entry_name or entry_name in normalized:
            return entry
    return None


def _enrich_confirmed_projects(resume: dict, projects: list[dict] | None,
                               attribution: dict | None, jd: dict, profile_text: str,
                               rules_text: str, packaging_text: str, llm,
                               extra_notes: str = "") -> dict:
    """已确认项目若没写、或只有裸代码工作点，补一次「背景/职责/成果」包装。

    最多补 2 个项目，控制调用成本；失败则退回 _ensure_confirmed_projects 的原始工作点。
    """
    if llm is None:
        return resume
    confirmed = _confirmed_projects(attribution, projects)
    if not confirmed:
        return resume
    entries = list(resume.get("projects") or [])
    enriched: list[str] = []
    for project, description in confirmed[:2]:
        name = str(project.get("name") or "").strip()
        if not name:
            continue
        target = _find_project_entry(entries, name)
        detail = _project_detail(
            project, description, jd, profile_text, rules_text, packaging_text, llm,
            extra_notes,
        )
        if detail is None:
            continue
        enriched.append(name)
        if target is None:
            entries.append(detail)
            continue
        for key in ("background", "responsibilities", "outcomes"):
            if detail.get(key):
                target[key] = detail[key]
        if detail.get("link") and not target.get("link"):
            target["link"] = detail["link"]
        if detail.get("tech"):
            target["tech"] = detail["tech"]
        if detail.get("role") and not target.get("role"):
            target["role"] = detail["role"]
        if target.get("responsibilities") or target.get("outcomes"):
            target["bullets"] = []
    if not enriched:
        return resume
    resume["projects"] = entries
    resume = _merge_experience_into_projects(resume)
    warnings = list(resume.get("warnings") or [])
    warnings.append(
        "已按你确认的归属，为项目补充背景/职责/成果："
        + "、".join(dict.fromkeys(enriched)) + "；请核对措辞。"
    )
    resume["warnings"] = list(dict.fromkeys(warnings))
    return resume


def _clean_experience_detail(data: dict, source: str) -> dict | None:
    """清洗单段经历润色结果：数字可核验，技术名有依据，去掉代码痕迹。"""
    if not isinstance(data, dict):
        return None
    source_numbers = set(NUMBER_RE.findall(source))

    def text(value) -> str:
        cleaned = _strip_code_refs(str(value or "").strip())
        if not cleaned:
            return ""
        if source_numbers and (set(NUMBER_RE.findall(cleaned)) - source_numbers):
            return ""
        return cleaned

    def items(key: str, limit: int) -> list[str]:
        value = data.get(key)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        cleaned = [_shorten_text(item, 100)
                   for item in (text(raw) for raw in value) if item]
        return _dedupe_bullets(cleaned)[:limit]

    detail = {
        "company": text(data.get("company")),
        "role": text(data.get("role")),
        "period": text(data.get("period")),
        "background": _shorten_text(text(data.get("background")), 200),
        "responsibilities": items("responsibilities", 4),
        "outcomes": items("outcomes", 2),
        "tech": [
            str(item).strip()
            for item in data.get("tech") or []
            if str(item).strip() and _fact_in_source(str(item), source)
        ][:8],
        "bullets": [],
    }
    detail["outcomes"] = _dedupe_outcomes(
        detail["responsibilities"], detail["outcomes"]
    )
    if not (
        detail["company"]
        or detail["background"]
        or detail["responsibilities"]
        or detail["outcomes"]
    ):
        return None
    return detail


def _find_experience_entry(entries: list[dict], company: str,
                           role: str = "") -> dict | None:
    company_norm = _norm_name(company)
    role_norm = _norm_name(role)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_company = _norm_name(entry.get("company"))
        entry_role = _norm_name(entry.get("role"))
        if company_norm and entry_company and (
            company_norm == entry_company
            or company_norm in entry_company
            or entry_company in company_norm
        ):
            return entry
        if not company_norm and role_norm and entry_role and role_norm == entry_role:
            return entry
    return None


def _experience_detail(item: dict, jd: dict, profile_text: str, rules_text: str,
                       packaging_text: str, llm, extra_notes: str = "") -> dict | None:
    company = str(item.get("company") or "").strip()
    role = str(item.get("role") or "").strip()
    period = str(item.get("period") or "").strip()
    selected = [
        str(value).strip() for value in (item.get("selected") or [])
        if str(value).strip()
    ]
    description = str(item.get("description") or "").strip()
    prompt = EXPERIENCE_DETAIL_PROMPT.format(
        company=company or "（未填写）",
        role=role or "（未填写）",
        period=period or "（未填写）",
        job=format_jd_for_prompt(jd),
        profile=(profile_text or "")[:3000],
        selected="\n".join(f"- {value}" for value in selected) or "（无）",
        description=description or "（无）",
        extra_notes=(extra_notes or "（无）")[:2000],
        packaging=(packaging_text or "（未配置包装心法）")[:1600],
        rules=(rules_text or "（未配置可执行规则）")[:2600],
    )
    try:
        from langchain_core.messages import HumanMessage

        response = llm.invoke([HumanMessage(content=prompt)])
        parsed = parse_json_object(response)
    except Exception:  # noqa: BLE001 - 单段润色失败退回用户原文
        return None
    if not parsed:
        return None
    source = "\n".join(
        (profile_text or "", company, role, period, "\n".join(selected),
         description, str(extra_notes or ""))
    )
    return _clean_experience_detail(parsed, source)


def _merge_user_courses(resume: dict, extra_notes: str,
                        profile_fields: dict | None) -> dict:
    """补充说明/档案里明确要主修课程时，保证字段一定存在并有内容。"""
    courses, generated = courses_from_request(extra_notes, profile_fields)
    if not courses:
        return resume
    merged: list[str] = []
    for item in list(courses) + list(resume.get("courses") or []):
        text = _strip_code_refs(str(item or "")).strip()
        if text and text not in merged:
            merged.append(text)
    resume["courses"] = merged[:12]
    if generated:
        warnings = list(resume.get("warnings") or [])
        warnings.append(
            "主修课程是按你的专业生成的常见课程，不是你的真实修读记录；"
            "投递前请在个人档案或补充说明里改成实际课程。"
        )
        resume["warnings"] = list(dict.fromkeys(warnings))
    return resume


def _merge_user_sections(resume: dict, extra_notes: str) -> dict:
    """补充说明里要求新增栏目：有内容就渲染，没内容就明确提醒。"""
    requested = sections_from_request(extra_notes)
    if not requested:
        return resume
    sections = list(resume.get("extra_sections") or [])
    warnings = list(resume.get("warnings") or [])
    suggestions = list(resume.get("suggestions") or [])
    for request in requested:
        title = str(request.get("title") or "").strip()
        items = [
            _strip_code_refs(str(item)).strip()
            for item in request.get("items") or []
            if str(item).strip()
        ]
        if not title:
            continue
        if not items:
            message = (
                f"你要求新增「{title}」栏目，但补充说明里没有给出具体内容；"
                f"请按「{title}：内容1、内容2」补充后再生成。"
            )
            warnings.append(message)
            suggestions.append(message)
            continue
        target = next(
            (section for section in sections if section.get("title") == title),
            None,
        )
        if target is None:
            sections.append({"title": title, "items": items})
        else:
            merged = list(target.get("items") or [])
            for item in items:
                if item not in merged:
                    merged.append(item)
            target["items"] = merged[:12]
    resume["extra_sections"] = sections
    resume["warnings"] = list(dict.fromkeys(warnings))
    resume["suggestions"] = list(dict.fromkeys(suggestions))
    return resume


def _enrich_experiences(resume: dict, attribution: dict | None, jd: dict,
                        profile_text: str, rules_text: str, packaging_text: str,
                        llm, extra_notes: str = "") -> dict:
    """对用户确认过的经历做一次聚焦润色，最多 2 段，控制调用成本。"""
    if llm is None:
        return resume
    items = [
        item for item in (attribution or {}).get("experiences") or []
        if isinstance(item, dict)
        and (
            str(item.get("description") or "").strip()
            or [value for value in item.get("selected") or [] if str(value).strip()]
        )
    ][:2]
    if not items:
        return resume
    entries = list(resume.get("experience") or [])
    enriched: list[str] = []
    for item in items:
        company = str(item.get("company") or "").strip()
        role = str(item.get("role") or "").strip()
        detail = _experience_detail(
            item, jd, profile_text, rules_text, packaging_text, llm, extra_notes
        )
        if detail is None:
            continue
        target = _find_experience_entry(entries, company, role)
        if target is None:
            detail["company"] = detail.get("company") or company
            detail["role"] = detail.get("role") or role
            detail["period"] = detail.get("period") or str(item.get("period") or "")
            entries.append(detail)
            enriched.append(company or role or "一段经历")
            continue
        for key in ("background", "responsibilities", "outcomes"):
            if detail.get(key):
                target[key] = detail[key]
        if detail.get("tech"):
            target["tech"] = detail["tech"]
        if detail.get("role") and not target.get("role"):
            target["role"] = detail["role"]
        if detail.get("period") and not target.get("period"):
            target["period"] = detail["period"]
        if target.get("responsibilities") or target.get("outcomes"):
            target["bullets"] = []
        enriched.append(company or role or "一段经历")
    if not enriched:
        return resume
    resume["experience"] = entries
    warnings = list(resume.get("warnings") or [])
    warnings.append(
        "已按你确认的实习内容润色工作经历："
        + "、".join(dict.fromkeys(enriched)) + "；请核对措辞。"
    )
    resume["warnings"] = list(dict.fromkeys(warnings))
    return resume


def _ensure_confirmed_experiences(resume: dict, attribution: dict | None) -> dict:
    """用户勾选/描述了实习内容后，保证对应经历有 bullets，不被模型漏写。"""
    items: list[dict] = []
    for item in (attribution or {}).get("experiences") or []:
        if not isinstance(item, dict):
            continue
        selected = [
            str(value).strip() for value in (item.get("selected") or [])
            if str(value).strip()
        ]
        description = str(item.get("description") or "").strip()
        if not selected and not description:
            continue
        items.append({
            "company": str(item.get("company") or "").strip(),
            "role": str(item.get("role") or "").strip(),
            "period": str(item.get("period") or "").strip(),
            "selected": selected,
            "description": description,
        })
    if not items:
        return resume
    entries = list(resume.get("experience") or [])
    added: list[str] = []
    for item in items:
        company = item["company"]
        bullets = item["selected"] + (
            [item["description"]] if item["description"] else []
        )
        bullets = _dedupe_bullets([
            _strip_code_refs(bullet) for bullet in bullets if bullet
        ])[:6]
        if not bullets:
            continue
        target = next(
            (
                entry for entry in entries
                if isinstance(entry, dict) and company
                and _norm_name(entry.get("company"))
                and (
                    _norm_name(entry.get("company")) == _norm_name(company)
                    or _norm_name(company) in _norm_name(entry.get("company"))
                    or _norm_name(entry.get("company")) in _norm_name(company)
                )
            ),
            None,
        )
        if target is None:
            entries.append({
                "company": company,
                "role": item["role"],
                "period": item["period"],
                "bullets": bullets,
            })
            added.append(company or "一段经历")
        elif not (
            target.get("bullets")
            or target.get("responsibilities")
            or target.get("outcomes")
        ):
            target["bullets"] = bullets
            if item["role"] and not target.get("role"):
                target["role"] = item["role"]
            if item["period"] and not target.get("period"):
                target["period"] = item["period"]
            added.append(company or "一段经历")
    if not added:
        return resume
    resume["experience"] = entries
    warnings = list(resume.get("warnings") or [])
    warnings.append(
        "已按你确认的实习内容补充工作经历："
        + "、".join(dict.fromkeys(added)) + "；请核对措辞。"
    )
    resume["warnings"] = list(dict.fromkeys(warnings))
    return resume


def generate_resume(profile_text: str, jd: dict, match: dict, llm=None,
                    project_profiles: list[dict] | None = None,
                    template_context: str = "",
                    answers: dict | None = None,
                    highlights: list[dict] | None = None,
                    knowledge: dict | None = None,
                    rules: str | None = None,
                    profile_fields: dict | None = None,
                    attribution: dict | None = None,
                    extra_notes: str = "",
                    zero_experience: dict | None = None) -> dict:
    """生成定制简历；失败时返回带警告的空结构，不编造内容。

    highlights 为用户已确认的亮点，会进入 prompt 的优先槽位并并入 fact_source，
    确保其事实（数字/技能）不被防幻觉清洗误删。
    attribution 为用户在内容确认弹窗中确认的项目归属：确认「全是我做的」的项目
    会作为可信素材注入 prompt，并在模型漏写时从代码工作点补全项目经历。
    knowledge 为简历写作知识（细则 + 范例），不传时自动从内置知识库加载。
    rules 可显式覆盖包装规则文本；不传时按岗位上下文从规则库选择。
    """
    if llm is None:
        return _empty_resume("当前模型服务不可用，未生成简历正文；请检查模型 API 配置。")

    knowledge = knowledge if knowledge is not None else load_resume_knowledge()
    style_profile = select_style_profile(jd, profile_text, profile_fields)
    style_text = style_to_text(style_profile)
    if template_context:
        style_text = (
            "用户已选择模板：模板的章节顺序、配色和版式优先。\n" + style_text
        )
    zero_text = zero_experience_to_text(zero_experience)
    if zero_text:
        extra_notes = f"{extra_notes}\n\n{zero_text}".strip()
    guidelines = str(knowledge.get("guidelines") or "").strip()
    packaging = str(knowledge.get("packaging") or "").strip()
    examples = select_example_texts(knowledge, jd).strip()
    selection = {"rules": [], "dropped": [], "version": ""}
    if rules is None:
        selection = select_rules(
            load_rule_library(),
            build_rule_context(jd, profile_text, profile_fields),
        )
        rules_text = rules_to_text(selection)
    else:
        rules_text = rules
    if not rules_text:
        rules_text = "（未配置可执行规则，按包装心法与标准规范表达）"
    confirmed_names = {
        _norm_name(profile.get("name"))
        for profile, _description in _confirmed_projects(attribution, project_profiles)
    }
    relevant_projects = rank_project_profiles(project_profiles or [], jd, top_k=6)
    projects_text = "\n\n".join(
        project_profile_to_text(
            profile,
            confirmed=bool(_norm_name(profile.get("name")))
            and _norm_name(profile.get("name")) in confirmed_names,
        )
        for profile in relevant_projects
    ) or "（未提供项目素材）"
    answers_text = answers_to_text(answers or {})
    highlights_text = highlights_to_text(highlights)
    attribution_text = attribution_to_text(attribution)
    prompt = RESUME_PROMPT.format(
        job=format_jd_for_prompt(jd),
        profile=profile_text[:20000],
        match=format_match_for_prompt(match),
        projects=projects_text[:12000],
        user_answers=answers_text or "（用户暂未补充）",
        highlights=highlights_text or "（用户未确认任何亮点）",
        attribution=attribution_text or "（用户尚未确认项目归属）",
        extra_notes=str(extra_notes or "").strip()[:6000] or "（无）",
        template=template_context[:4000] or "（未提供模板，按标准结构组织）",
        guidelines=guidelines or "（未配置写作细则，按标准简历规范输出）",
        packaging=packaging[:2500] or "（未配置包装心法）",
        rules=rules_text or "（未配置可执行规则，按包装心法表达）",
        style_guide=(style_text + "\n\n" + str(knowledge.get("style_guide") or ""))[:4000]
        or "（未配置样式细则，按清晰、留白、层级一致的标准输出）",
        hr_view=str(knowledge.get("hr_view") or "")[:4000]
        or "（未配置 HR 视角细则，按招聘方快速筛选的标准输出）",
        examples=examples or "（未提供范例，按标准结构组织）",
    )
    started = time.perf_counter()
    try:
        from langchain_core.messages import HumanMessage

        response = llm.invoke([HumanMessage(content=prompt)])
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        raw = content_text(response)
        parsed = parse_json_object(raw)
    except Exception as exc:  # noqa: BLE001 - 把失败原因交给 Web 警告区
        detail = str(exc).strip()[:300]
        return _empty_resume(f"模型调用失败：{detail or exc.__class__.__name__}")
    if not parsed:
        snippet = " ".join(raw.strip().split())[:160]
        return _empty_resume(
            "模型未返回有效 JSON，未生成简历正文；原始输出片段：" + snippet
        )
    fact_source = "\n".join(
        (profile_text, projects_text, answers_text, highlights_text,
         attribution_text, str(extra_notes or ""))
    )
    result = _clean_resume(parsed, fact_source)
    result = _merge_user_courses(result, extra_notes, profile_fields)
    result = _merge_user_sections(result, extra_notes)
    result = merge_zero_experience(result, zero_experience)
    detail_rules = "\n\n".join(
        part for part in (
            rules_text,
            style_text,
            str(knowledge.get("hr_view") or ""),
        ) if part
    )
    result = _enrich_experiences(
        result, attribution, jd, profile_text, detail_rules, packaging, llm, extra_notes
    )
    result = _ensure_confirmed_experiences(result, attribution)
    result = _enrich_confirmed_projects(
        result, project_profiles, attribution, jd, profile_text,
        detail_rules, packaging, llm, extra_notes,
    )
    result = _ensure_confirmed_projects(result, project_profiles, attribution)
    result = _ensure_resume_completeness(
        result, profile_text, profile_fields, relevant_projects
    )
    result = _strip_low_value_resume(result)
    result["style_profile"] = style_profile.get("id")
    result["layout"] = profile_layout(style_profile)
    result = _zero_experience_guidance(result, profile_fields, jd)
    for experience in result.get("experience") or []:
        experience["company_tag"] = company_tag(experience.get("company"))
    if not result.get("summary"):
        result["summary"] = _fallback_summary(profile_fields, result)
    if rules_text:
        result["notice"] = PACKAGING_NOTICE
    result["knowledge"] = {
        "version": str(knowledge.get("version") or ""),
        "rules_version": selection.get("version", ""),
        "examples": example_titles(examples),
        "rules": [rule["id"] for rule in selection.get("rules") or []],
        "dropped": selection.get("dropped") or [],
    }
    result["metrics"] = {
        "prompt_chars": len(prompt),
        "elapsed_ms": elapsed_ms,
        **_extract_usage(response),
    }
    result["quality"] = audit_resume(
        result, jd, profile_text=profile_text,
        project_profiles=project_profiles, extra_text=extra_notes,
    )
    return result


def format_jd_for_prompt(jd: dict) -> str:
    lines = [
        f"岗位：{jd.get('title', '')}",
        f"公司：{jd.get('company', '')}",
        f"城市：{jd.get('city', '')}",
        f"薪资：{jd.get('salary', '')}",
        f"经验：{jd.get('experience', '')}",
        f"学历：{jd.get('education', '')}",
        f"技能：{', '.join(jd.get('skills', []))}",
        "职责：" + "；".join(jd.get("responsibilities", [])),
        "要求：" + "；".join(jd.get("requirements", [])),
    ]
    return "\n".join(line for line in lines if line.split("：", 1)[-1])


def format_match_for_prompt(match: dict) -> str:
    if not match:
        return "（未做匹配分析）"
    return "\n".join([
        f"匹配分：{match.get('score', 0)}",
        f"命中技能：{', '.join(match.get('matched_skills', []))}",
        f"缺失技能：{', '.join(match.get('missing_skills', []))}",
    ])


def resume_plain_text(resume: dict, name: str = "", include_title: bool = True,
                      contact: dict | None = None) -> str:
    """把结构化简历渲染为可读纯文本。include_title=False 时不输出标题行。"""
    lines = ([name or "个人简历", "=" * 40] if include_title else [])
    labels = {"phone": "电话", "email": "邮箱", "wechat": "微信", "homepage": "主页"}
    contact_line = " | ".join(
        f"{labels[key]}：{contact[key]}" for key in labels
        if contact and str(contact.get(key) or "").strip()
    )
    if contact_line:
        lines += ([""] if lines else []) + [contact_line]
    if resume.get("summary"):
        lines += ["", "【职业概述】", resume["summary"]]
    lines += ["", "【教育背景】"]
    if resume.get("education"):
        for item in resume["education"]:
            lines.append(" | ".join(
                str(item.get(key, "")).strip()
                for key in ("school", "degree", "major", "period")
                if str(item.get(key, "")).strip()
            ))
            honors = item.get("honors") or []
            if isinstance(honors, str):
                honors = [honors]
            if honors:
                lines.append("  荣誉：" + "、".join(map(str, honors)))
    else:
        lines.append("（待补充：学校 / 学历 / 专业 / 时间）")
    if resume.get("courses"):
        lines += ["", "【主修课程】", "、".join(str(item) for item in resume["courses"])]
    skill_groups = resume.get("skill_groups") or []
    if skill_groups:
        lines += ["", "【专业技能】"]
        for group in skill_groups:
            label = str(group.get("label") or "").strip()
            items = [str(item) for item in group.get("items") or [] if str(item).strip()]
            if label and items:
                lines.append(f"{label}：{'、'.join(items)}")
    elif resume.get("skills"):
        lines += ["", "【专业技能】", "、".join(str(s) for s in resume["skills"])]
    for section, title in (("experience", "工作经历"), ("projects", "项目经历")):
        items = resume.get(section) or []
        if items:
            lines += ["", f"【{title}】"]
            for item in items:
                head = " | ".join(
                    str(item.get(key, "")).strip()
                    for key in ("company", "role", "name", "period")
                    if str(item.get(key, "")).strip()
                )
                lines.append(head)
                bullets = item.get("bullets") or []
                if isinstance(bullets, str):
                    bullets = [bullets]
                if section in ("experience", "projects"):
                    if section == "projects" and item.get("link"):
                        lines.append("  链接：" + str(item["link"]))
                    background = str(item.get("background") or "").strip()
                    if background:
                        lines.append(f"  背景：{background}")
                    responsibilities = item.get("responsibilities") or []
                    outcomes = item.get("outcomes") or []
                    if responsibilities:
                        lines += [f"  - {bullet}" for bullet in responsibilities]
                    if outcomes:
                        lines += [f"  - 成果：{bullet}" for bullet in outcomes]
                    if not responsibilities and not outcomes:
                        lines += [f"  - {bullet}" for bullet in bullets]
                else:
                    lines += [f"  - {bullet}" for bullet in bullets]
                tech = item.get("tech") or []
                if tech:
                    lines.append("  技术栈：" + "、".join(map(str, tech)))
    if resume.get("awards"):
        lines += ["", "【开源贡献与荣誉】"]
        lines += [f"  - {award}" for award in resume["awards"]]
    for section in resume.get("extra_sections") or []:
        title = str(section.get("title") or "").strip()
        items = [str(item) for item in section.get("items") or [] if str(item).strip()]
        if title and items:
            lines += ["", f"【{title}】"]
            lines += [f"  - {item}" for item in items]
    if resume.get("self_evaluation"):
        lines += ["", "【自我评价】", resume["self_evaluation"]]
    if resume.get("suggestions"):
        lines += ["", "【投递前建议（不属于简历正文）】"]
        lines += [f"  - {item}" for item in resume["suggestions"]]
    if resume.get("notice"):
        lines += ["", "【使用提醒（不属于简历正文）】", str(resume["notice"])]
    return "\n".join(lines)


__all__ = ["EMPTY_RESUME", "format_jd_for_prompt", "generate_resume", "resume_plain_text"]
