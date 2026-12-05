"""LLM-as-judge：按四个维度给定制简历打分。

这是“可运行接口 + 可复现提示词”，不是已经完成的人类校准。真实校准需要
至少 30 条人工评分；仓库里的 `judge_calibration.jsonl` 明确标记为 synthetic，
只能用来验证解析/排序流程，不能对外宣称与人类判断一致。
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

RUBRIC = {
    "relevance": "与 JD 的相关性：是否覆盖核心职责/技能，而不是堆通用词",
    "factuality": "事实性：是否只使用素材中可核验的信息，无编造数字/头衔",
    "specificity": "具体性：是否有场景、动作、技术细节和结果，而非空话",
    "readability": "可读性：结构清楚、bullet 长度适中、无重复和病句",
}
DIMENSIONS = tuple(RUBRIC)

PROMPT = """你是严格的中文技术招聘面试官。请按 1-5 分评价这份定制简历。
评分维度：
- relevance：与 JD 的相关性
- factuality：事实性，是否只使用给定素材
- specificity：具体性，是否有场景/动作/结果
- readability：可读性

只输出 JSON，不要解释：
{{"relevance": 1-5, "factuality": 1-5, "specificity": 1-5, "readability": 1-5,
  "reason": "一句话理由"}}

JD：
{jd}

简历：
{resume}
"""


def parse_judge_response(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", str(text or ""), re.S)
    if not match:
        raise ValueError("judge response has no JSON object")
    data = json.loads(match.group(0))
    scores = {}
    for name in DIMENSIONS:
        value = float(data.get(name, 0))
        scores[name] = max(1, min(5, int(round(value))))
    scores["average"] = round(sum(scores[name] for name in DIMENSIONS) / len(DIMENSIONS), 2)
    scores["reason"] = str(data.get("reason", ""))[:200]
    return scores


def judge_resume(llm, jd: dict, resume: dict) -> dict[str, Any]:
    jd_text = "\n".join([
        str(jd.get("title") or ""),
        "技能：" + "、".join(str(item) for item in jd.get("skills") or []),
        "职责：" + "；".join(str(item) for item in jd.get("responsibilities") or []),
        "要求：" + "；".join(str(item) for item in jd.get("requirements") or []),
    ])
    resume_text = json.dumps(resume, ensure_ascii=False)[:8000]
    response = llm.invoke(PROMPT.format(jd=jd_text, resume=resume_text))
    content = getattr(response, "content", response)
    return parse_judge_response(content if isinstance(content, str) else str(content))


def spearman(left: list[float], right: list[float]) -> float:
    """无 scipy 依赖的 Spearman 秩相关。"""
    if len(left) != len(right) or len(left) < 2:
        return 0.0

    def ranks(values):
        order = sorted(range(len(values)), key=lambda i: values[i])
        result = [0.0] * len(values)
        index = 0
        while index < len(order):
            end = index
            while end + 1 < len(order) and values[order[end + 1]] == values[order[index]]:
                end += 1
            rank = (index + end) / 2 + 1
            for position in range(index, end + 1):
                result[order[position]] = rank
            index = end + 1
        return result

    a, b = ranks(left), ranks(right)
    mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
    numerator = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
    denominator = math.sqrt(sum((x - mean_a) ** 2 for x in a) * sum((y - mean_b) ** 2 for y in b))
    return round(numerator / denominator, 3) if denominator else 0.0


__all__ = ["RUBRIC", "DIMENSIONS", "judge_resume", "parse_judge_response", "spearman"]
