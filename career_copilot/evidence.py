"""简历论断与素材的证据账本。

解决的问题：简历读起来很顺，但某些句子在用户素材里找不到依据。这里不调用模型，
只用可解释的文本匹配把每条 bullet 标记为 supported / weak / unsupported，并对
数字和“独立/主导/从 0 到 1”这类高风险断言单独收紧。

它是“防编造”的第二道闸：第一道是生成时的 clean/ground，第二道是生成后的审计。
"""

from __future__ import annotations

import re
from typing import Any

NUMBER_PATTERN = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|ms|s|万|个|条|次|人|倍|小时|分钟|天|周|月|QPS|qps|k|K|\+)?"
)
RISKY_PATTERNS = (
    "独立", "主导", "从0到1", "从 0 到 1", "负责人", "第一作者", "唯一",
    "大幅", "显著", "翻倍", "数倍", "全权", "统筹",
)
PUNCT = re.compile(r"[\s，。；、,.;:：()（）\[\]【】\-—/\\|]+")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _norm(value: str) -> str:
    return PUNCT.sub("", (value or "").lower())


def _bigrams(value: str) -> set[str]:
    clean = _norm(value)
    return {clean[index:index + 2] for index in range(max(0, len(clean) - 1))}


def _similarity(left: str, right: str) -> float:
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _item_text(item: Any) -> str:
    if isinstance(item, dict):
        for key in ("summary", "description", "text", "name", "title"):
            if item.get(key):
                return _text(item[key])
        return ""
    return _text(item)


def _profile_chunks(profile_text: str, projects: list[dict] | None = None,
                    extra_text: str = "") -> list[dict]:
    chunks: list[dict] = []
    for line in (profile_text or "").splitlines():
        line = line.strip(" -\t")
        if line:
            chunks.append({"source": "用户背景", "text": line})
    for project in projects or []:
        if not isinstance(project, dict):
            continue
        name = _text(project.get("name") or project.get("title"))
        for key in (
            "description", "background", "role", "tech", "highlights",
            "responsibilities", "outcomes", "readme", "summary",
            "one_liner", "features", "evidence", "tech_stack", "code_points",
        ):
            value = project.get(key)
            values = value if isinstance(value, (list, tuple)) else [value]
            for item in values:
                text = _item_text(item)
                if text:
                    chunks.append({"source": f"项目 {name or '未命名'}", "text": text})
    for line in (extra_text or "").splitlines():
        line = line.strip(" -\t")
        if line:
            chunks.append({"source": "用户补充", "text": line})
    return chunks


def _numbers(value: str) -> set[str]:
    return {match.group(0).replace(" ", "") for match in NUMBER_PATTERN.finditer(value or "")
            if any(char.isdigit() for char in match.group(0))}


def _source_text(chunks: list[dict]) -> str:
    return "\n".join(chunk["text"] for chunk in chunks)


def _claim_texts(resume: dict) -> list[dict]:
    claims: list[dict] = []
    for section, key in (("工作经历", "experience"), ("项目经历", "projects")):
        for item in resume.get(key) or []:
            if not isinstance(item, dict):
                continue
            label = _text(item.get("company") or item.get("name") or item.get("role"))
            for field, field_label in (
                ("background", "背景"), ("responsibilities", "职责"),
                ("outcomes", "成果"), ("bullets", "描述"),
            ):
                value = item.get(field)
                values = value if isinstance(value, (list, tuple)) else [value]
                for entry in values:
                    text = _text(entry)
                    if text:
                        claims.append({
                            "section": section, "label": label,
                            "field": field_label, "text": text,
                        })
    return claims


def _coverage(claim: str, source: str) -> float:
    """claim 的二元组有多少能在素材里找到，长句比 Jaccard 更公平。"""
    claim_grams, source_grams = _bigrams(claim), _bigrams(source)
    if not claim_grams:
        return 0.0
    return len(claim_grams & source_grams) / len(claim_grams)


def _judge(claim: str, chunks: list[dict]) -> tuple[str, list[dict], list[str]]:
    source_text = _source_text(chunks)
    coverage = _coverage(claim, source_text)
    ranked = sorted(
        chunks, key=lambda chunk: _similarity(claim, chunk["text"]), reverse=True
    )
    best_sources = ranked[:2]
    claim_numbers = _numbers(claim)
    source_numbers = _numbers(source_text)
    missing_numbers = sorted(claim_numbers - source_numbers)
    risky = [word for word in RISKY_PATTERNS if word in claim]
    issues = missing_numbers + [f"高风险措辞：{word}" for word in risky]
    if issues:
        status = "unsupported"
    elif coverage >= 0.3:
        status = "supported"
    elif coverage >= 0.12:
        status = "weak"
    else:
        status = "unsupported"
    return status, best_sources, issues


def build_evidence_ledger(resume: dict, profile_text: str = "",
                          projects: list[dict] | None = None,
                          extra_text: str = "") -> dict:
    """返回逐条证据和汇总，不修改简历。"""
    chunks = _profile_chunks(profile_text, projects, extra_text)
    claims: list[dict] = []
    for claim in _claim_texts(resume or {}):
        status, sources, issues = _judge(claim["text"], chunks)
        claims.append({
            **claim,
            "status": status,
            "confidence": round(_similarity(claim["text"], " ".join(
                chunk["text"] for chunk in sources
            )), 2) if sources else 0.0,
            "sources": [f"{chunk['source']}：{chunk['text'][:80]}" for chunk in sources[:2]],
            "issues": issues,
        })
    counts = {
        "supported": sum(1 for claim in claims if claim["status"] == "supported"),
        "weak": sum(1 for claim in claims if claim["status"] == "weak"),
        "unsupported": sum(1 for claim in claims if claim["status"] == "unsupported"),
    }
    total = len(claims)
    score = 100
    if total:
        score -= round(counts["unsupported"] / total * 55)
        score -= round(counts["weak"] / total * 10)
    warnings: list[str] = []
    if counts["unsupported"]:
        examples = "；".join(
            claim["text"][:45] for claim in claims if claim["status"] == "unsupported"
        )[:180]
        warnings.append(
            f"有 {counts['unsupported']} 条内容在素材里找不到依据：{examples}"
        )
    if any(claim.get("issues") for claim in claims):
        warnings.append("部分数字或强断言无法从素材核验，投递前请逐条确认")
    return {
        "score": max(0, min(100, score)),
        "total": total,
        "counts": counts,
        "claims": claims,
        "warnings": warnings,
    }


__all__ = ["build_evidence_ledger"]
