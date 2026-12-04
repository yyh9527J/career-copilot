"""岗位搜索查询扩展：用同义词和常见岗位叫法扩大召回，不改变用户确认的方向。"""

from __future__ import annotations

import re

# 触发词 -> 同义岗位叫法；只在用户查询/岗位方向命中时追加。
ALIASES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("ai应用", "ai 应用", "大模型应用", "agent", "智能体"),
     ("AI应用开发", "大模型应用开发", "LLM应用开发", "Agent开发")),
    (("后端", "服务端", "server"),
     ("后端开发", "服务端开发", "Java后端", "Python后端")),
    (("前端", "web前端", "web 前端"),
     ("前端开发", "Web前端", "React前端")),
    (("数据开发", "数据工程", "数仓"),
     ("数据开发", "数据工程", "大数据开发")),
    (("算法", "机器学习", "深度学习"),
     ("算法工程师", "机器学习工程师", "AI算法")),
    (("产品经理", "产品运营"),
     ("产品经理", "产品运营", "B端产品经理")),
    (("测试", "qa"),
     ("测试开发", "自动化测试", "QA工程师")),
    (("运维", "sre"),
     ("运维开发", "SRE", "平台工程")),
    (("设计", "ui", "ux", "交互"),
     ("UI设计", "UX设计", "交互设计")),
)


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).lower()


def expand_job_queries(query: str, city: str = "", role: str = "",
                       max_variants: int = 4) -> list[str]:
    """返回去重后的查询组；第一条始终是用户确认的原查询。"""
    base = " ".join(str(query or "").split())
    if not base:
        return []
    limit = max(1, min(int(max_variants or 4), 8))
    variants = [base]
    haystack = _norm(f"{base} {role}")
    city_text = " ".join(str(city or "").split())
    for triggers, aliases in ALIASES:
        if not any(_norm(trigger) in haystack for trigger in triggers):
            continue
        for alias in aliases:
            candidate = f"{city_text} {alias}".strip() if city_text else alias
            if _norm(candidate) not in {_norm(item) for item in variants}:
                variants.append(candidate)
            if len(variants) >= limit:
                return variants
    return variants


__all__ = ["ALIASES", "expand_job_queries"]
