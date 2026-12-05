"""生成 30 条合成 judge 校准样本。

`labeler` 固定为 synthetic：这些分数用于验证“解析、排序、Spearman 计算”链路，
**不是人工标注**。要做真实校准，把本文件替换为至少 30 条人工评分并改 labeler。
"""

from __future__ import annotations

import json
from pathlib import Path

JD = {
    "title": "AI 应用开发实习生",
    "skills": ["Python", "FastAPI", "LangGraph", "RAG"],
    "responsibilities": ["开发文档问答 Agent", "做检索与证据核验"],
}

LEVELS = [
    (5, "负责基于 LangGraph 的文档问答 Agent，使用 FastAPI 提供接口，引用召回率 86%。"),
    (4, "参与文档问答 Agent 开发，使用 LangGraph 与 FastAPI，完成检索链路。"),
    (3, "参与 AI 应用开发，使用 Python 和 LangGraph，做过文档问答。"),
    (2, "参与后端开发，写接口，了解一些 AI 技术。"),
    (1, "负责公司核心 AI 平台，独立提升效率 300%。"),
]
FILLERS = ["", "（校招版）", "（压缩版）", "（项目版）", "（实习版）", "（社招版）"]


def build() -> list[dict]:
    rows = []
    index = 0
    for score, text in LEVELS:
        for suffix in FILLERS:
            index += 1
            rows.append({
                "id": f"j{index:02d}",
                "jd": JD,
                "resume_excerpt": text + suffix,
                "human_score": score,
                "labeler": "synthetic",
            })
    return rows


if __name__ == "__main__":
    target = Path(__file__).with_name("judge_calibration.jsonl")
    rows = build()
    target.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} synthetic calibration rows")
