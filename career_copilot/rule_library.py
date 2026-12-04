"""包装规则库：结构化规则加载、岗位上下文推断、冲突消解与预算选择。

规则存放在 ``knowledge/resume/rules/library.jsonl``，一行一条。运行时：
1. 按岗位族、阶段、行业、JD 特征与语言过滤；
2. 按分层权重、编辑优先级、使用效用与来源支持度打分排序；
3. 处理 override_core、refines 与 conflicts_with；
4. 在字符预算内选取，保证提示词长度不随规则库增长而膨胀。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from career_copilot.resume_knowledge import KNOWLEDGE_DIR

RULES_DIR = "rules"
RULES_FILE = "library.jsonl"
LAYER_WEIGHT = {
    "core": 1.00,
    "role": 0.85,
    "stage": 0.75,
    "jd_feature": 0.70,
    "industry": 0.60,
}
LAYER_ORDER = ("core", "role", "stage", "industry", "jd_feature")
DEFAULT_BUDGETS = {
    "core": 1200,
    "role": 1200,
    "stage": 500,
    "industry": 500,
    "jd_feature": 500,
}
DEFAULT_LANGUAGE = "zh"

_ROLE_KEYWORDS = {
    "backend": ["后端", "服务端", "java", "spring", "golang", "go", "python", "c++", "php", "node"],
    "frontend": ["前端", "react", "vue", "typescript", "javascript", "web"],
    "algo": ["算法", "机器学习", "深度学习", "nlp", "cv", "推荐", "大模型", "llm"],
    "data": ["数据分析", "数据开发", "数据科学", "数仓", "bi", "sql"],
    "product": ["产品经理", "产品", "需求", "prd"],
    "design": ["设计", "ui", "ux", "交互", "视觉"],
    "ops": ["运营", "增长", "用户运营", "内容运营"],
    "test": ["测试", "qa"],
    "devops": ["运维", "devops", "sre", "kubernetes"],
}
_INDUSTRY_KEYWORDS = {
    "foreign": ["外企", "外资", "海外", "跨国", "global"],
    "finance": ["金融", "银行", "证券", "保险", "风控", "支付", "基金"],
    "academic": ["高校", "科研", "研究所", "论文", "博士", "学术"],
    "manufacturing": ["制造", "汽车", "工业", "硬件", "芯片", "半导体"],
    "internet": ["互联网", "电商", "社交", "短视频", "游戏", "saas", "平台"],
}
_FEATURE_KEYWORDS = {
    "quant_heavy": ["量化", "数据驱动", "指标", "优化", "提升", "降低", "增长", "效率"],
    "open_source": ["开源", "github", "社区", "contributor", "maintainer"],
    "leadership": ["管理", "带队", "负责人", "团队管理", "lead", "leader"],
    "english": ["英语", "english", "fluent", "海外", "跨语言"],
    "business": ["业务", "商业", "营收", "gmv", "转化", "留存"],
}

_ASCII_RE = re.compile(r"[A-Za-z0-9+#.\- ]+")
_CACHE: dict[str, tuple[tuple, dict]] = {}


def _contains(word: str, text: str) -> bool:
    word = str(word or "").strip()
    text = str(text or "")
    if not word:
        return False
    if _ASCII_RE.fullmatch(word):
        return bool(re.search(
            rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])",
            text, flags=re.IGNORECASE,
        ))
    return word.casefold() in text.casefold()


def _jd_text(jd: dict) -> str:
    parts = [
        str(jd.get("title") or ""),
        str(jd.get("company") or ""),
        " ".join(str(s) for s in jd.get("skills") or []),
        " ".join(str(s) for s in jd.get("responsibilities") or []),
        " ".join(str(s) for s in jd.get("requirements") or []),
    ]
    return " ".join(parts)


def _infer_role(text: str) -> str:
    scores = {
        role: sum(1 for word in words if _contains(word, text))
        for role, words in _ROLE_KEYWORDS.items()
    }
    best = max(scores, key=lambda role: scores[role])
    return best if scores[best] else "general"


def _infer_industry(text: str) -> str:
    for industry, words in _INDUSTRY_KEYWORDS.items():
        if any(_contains(word, text) for word in words):
            return industry
    return ""


def _infer_features(text: str) -> list[str]:
    return [
        name for name, words in _FEATURE_KEYWORDS.items()
        if any(_contains(word, text) for word in words)
    ]


def _infer_stage(profile_text: str, profile_fields: dict | None) -> str:
    experiences = (profile_fields or {}).get("experience") if isinstance(profile_fields, dict) else None
    if isinstance(experiences, list) and experiences:
        roles = [
            str(item.get("role") or item.get("position") or "")
            for item in experiences if isinstance(item, dict)
        ]
        if any(role and not re.search(r"实习|intern", role, re.IGNORECASE) for role in roles):
            return "experienced"
        return "intern"
    text = profile_text or ""
    if re.search(r"转行|跨行|转岗", text):
        return "transition"
    if re.search(r"应届|校招|在校|\d{4}\s*届", text):
        return "campus"
    if re.search(r"实习", text):
        return "intern"
    if re.search(r"\d+\s*年.{0,6}(?:经验|工作)", text):
        return "experienced"
    return ""


def build_rule_context(jd: dict | None, profile_text: str = "",
                       profile_fields: dict | None = None,
                       language: str = DEFAULT_LANGUAGE) -> dict:
    """从 JD 与用户背景推断规则筛选上下文。"""
    jd = jd or {}
    text = _jd_text(jd)
    return {
        "language": language,
        "role_family": _infer_role(text),
        "industry": _infer_industry(text),
        "stage": _infer_stage(profile_text, profile_fields),
        "jd_features": _infer_features(text),
    }


def _normalize_rule(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    rule_id = str(raw.get("id") or "").strip()
    text = str(raw.get("text") or "").strip()
    if not rule_id or not text:
        return None
    layer = str(raw.get("layer") or "core").strip().lower()
    if layer not in LAYER_WEIGHT:
        layer = "core"

    def string_list(key: str) -> list[str]:
        value = raw.get(key)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    def number(key: str, default: float, low: float, high: float) -> float:
        try:
            value = float(raw.get(key, default))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    return {
        "id": rule_id,
        "text": text,
        "category": str(raw.get("category") or "expression").strip(),
        "layer": layer,
        "roles": string_list("roles"),
        "stages": string_list("stages"),
        "industries": string_list("industries"),
        "jd_features": string_list("jd_features"),
        "languages": string_list("languages"),
        "priority": number("priority", 50, 0, 100),
        "utility": number("utility", 0.5, 0, 1),
        "support_sources": int(number("support_sources", 0, 0, 10000)),
        "pin": bool(raw.get("pin")),
        "override_core": bool(raw.get("override_core")),
        "conflicts_with": string_list("conflicts_with"),
        "refines": string_list("refines"),
        "status": str(raw.get("status") or "active").strip().lower(),
    }


def _copy(library: dict) -> dict:
    return {
        "rules": [{**rule, "roles": list(rule["roles"]), "stages": list(rule["stages"]),
                   "industries": list(rule["industries"]),
                   "jd_features": list(rule["jd_features"]),
                   "languages": list(rule["languages"]),
                   "conflicts_with": list(rule["conflicts_with"]),
                   "refines": list(rule["refines"])}
                  for rule in library.get("rules", [])],
        "warnings": list(library.get("warnings", [])),
        "version": library.get("version", ""),
    }


def load_rule_library(base_dir: str | Path | None = None) -> dict:
    """加载 JSONL 规则库；文件缺失时返回空库，坏行跳过并给出警告。"""
    base = Path(base_dir) if base_dir is not None else KNOWLEDGE_DIR
    path = base / RULES_DIR / RULES_FILE
    try:
        key = str(base.resolve())
    except OSError:
        key = str(base)
    signature = (path.stat().st_mtime_ns, path.stat().st_size) if path.is_file() else ()
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return _copy(cached[1])

    rules: list[dict] = []
    warnings: list[str] = []
    version = ""
    if path.is_file():
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raw = ""
            warnings.append(f"读取规则库失败：{exc}")
        if raw:
            version = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
        seen: set[str] = set()
        for line_no, line in enumerate(raw.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                warnings.append(f"规则库第 {line_no} 行不是合法 JSON：{exc.msg}")
                continue
            rule = _normalize_rule(item)
            if rule is None:
                warnings.append(f"规则库第 {line_no} 行缺少 id 或 text，已跳过")
                continue
            if rule["id"] in seen:
                warnings.append(f"规则 {rule['id']} 重复，已忽略后一条")
                continue
            seen.add(rule["id"])
            if rule["status"] == "active":
                rules.append(rule)

    library = {"rules": rules, "warnings": warnings, "version": version}
    _CACHE[key] = (signature, library)
    return _copy(library)


def _scope_match(rule: dict, context: dict) -> bool:
    languages = rule["languages"]
    if languages and context.get("language") not in languages:
        return False
    roles = rule["roles"]
    if roles and "*" not in roles and context.get("role_family") not in roles:
        return False
    if rule["stages"] and context.get("stage") not in rule["stages"]:
        return False
    if rule["industries"] and context.get("industry") not in rule["industries"]:
        return False
    if rule["jd_features"]:
        if not set(rule["jd_features"]) & set(context.get("jd_features") or []):
            return False
    return True


def _fit(rule: dict, context: dict) -> float:
    fit = 1.0
    roles = rule["roles"]
    if roles and "*" not in roles and context.get("role_family") in roles:
        fit += 0.05
    if rule["stages"] and context.get("stage") in rule["stages"]:
        fit += 0.05
    if rule["industries"] and context.get("industry") in rule["industries"]:
        fit += 0.05
    if rule["jd_features"]:
        hits = len(set(rule["jd_features"]) & set(context.get("jd_features") or []))
        fit += 0.05 * min(hits, 2)
    return min(fit, 1.15)


def _score(rule: dict, context: dict) -> float:
    support = math.log1p(rule["support_sources"]) / math.log1p(20)
    return (
        100 * LAYER_WEIGHT[rule["layer"]] * _fit(rule, context)
        + 0.6 * rule["priority"]
        + 20 * rule["utility"]
        + 10 * min(1.0, support)
    )


def _rank_key(rule: dict) -> tuple:
    return (
        -round(rule.get("score", 0.0), 2),
        -rule["priority"],
        -rule["utility"],
        -rule["support_sources"],
        rule["id"],
    )


def _is_conflict(first: dict, second: dict) -> bool:
    return (second["id"] in first["conflicts_with"]
            or first["id"] in second["conflicts_with"])


def _apply_core_guard(candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    removed: dict[str, str] = {}
    for rule in candidates:
        if not rule["override_core"]:
            continue
        for core in candidates:
            if core["layer"] != "core" or core["pin"]:
                continue
            if _is_conflict(rule, core):
                removed[core["id"]] = rule["id"]
    kept = [rule for rule in candidates if rule["id"] not in removed]
    dropped = [
        {"id": rule_id, "by": winner, "reason": "override_core"}
        for rule_id, winner in removed.items()
    ]
    return kept, dropped


def _resolve(candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    candidates, dropped = _apply_core_guard(candidates)
    selected: list[dict] = []
    for rule in sorted(candidates, key=_rank_key):
        blocker = next((item for item in selected if _is_conflict(rule, item)), None)
        if blocker is not None:
            dropped.append({"id": rule["id"], "by": blocker["id"], "reason": "conflict"})
            continue
        if rule["refines"]:
            selected = [item for item in selected if item["id"] not in rule["refines"]]
        selected.append(rule)
    return selected, dropped


def _fill(selected: list[dict], budgets: dict) -> tuple[list[dict], list[dict]]:
    chosen: list[dict] = []
    dropped: list[dict] = []
    for layer in LAYER_ORDER:
        used = 0
        budget = int(budgets.get(layer, 0))
        for rule in sorted([item for item in selected if item["layer"] == layer], key=_rank_key):
            length = len(rule["text"]) + 2
            if used + length > budget:
                dropped.append({"id": rule["id"], "by": None, "reason": "budget"})
                continue
            chosen.append(rule)
            used += length
    return chosen, dropped


def select_rules(library: dict, context: dict,
                 budgets: dict | None = None) -> dict:
    """按上下文过滤、消解冲突并按预算选择规则。"""
    prepared = [
        {**rule, "score": round(_score(rule, context), 2)}
        for rule in library.get("rules") or []
    ]
    candidates = [rule for rule in prepared if _scope_match(rule, context)]
    resolved, dropped = _resolve(candidates)
    chosen, budget_dropped = _fill(resolved, budgets or DEFAULT_BUDGETS)
    return {
        "rules": chosen,
        "dropped": dropped + budget_dropped,
        "version": library.get("version", ""),
    }


def rules_to_text(selection: dict) -> str:
    """把选中的规则拼成提示词文本，不暴露内部 ID。"""
    return "\n".join(f"- {rule['text']}" for rule in selection.get("rules") or [])


__all__ = [
    "DEFAULT_BUDGETS",
    "LAYER_WEIGHT",
    "build_rule_context",
    "load_rule_library",
    "rules_to_text",
    "select_rules",
]
