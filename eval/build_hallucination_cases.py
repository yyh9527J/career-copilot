"""生成 50 条合成证据核验用例（supported / weak / unsupported）。

这些用例用于回归证据账本，不是真实简历标注；真实简历样本含 PII，不进入仓库。
"""

from __future__ import annotations

import json
from pathlib import Path

SUPPORTED = [
    ("负责 FastAPI 订单接口开发，QPS 3000，P95 延迟 120ms", "负责 FastAPI 订单接口开发，QPS 3000，P95 延迟 120ms"),
    ("使用 LangGraph 实现多轮文档问答与引用溯源", "使用 LangGraph 实现多轮文档问答与引用溯源"),
    ("用 pytest 参数化覆盖 120 个接口", "用 pytest 参数化覆盖 120 个接口"),
    ("基于 BM25 与向量召回搭建企业知识库", "基于 BM25 与向量召回搭建企业知识库"),
    ("在 Linux 上部署 Docker 化的推理服务", "在 Linux 上部署 Docker 化的推理服务"),
]
UNSUPPORTED = [
    ("独立将接口性能提升 37%", "参与订单接口开发与性能排查"),
    ("主导推荐系统召回率从 0.2 提升到 0.6", "参与推荐系统召回模块开发"),
    ("从 0 到 1 搭建公司级大模型平台", "参与大模型应用的功能开发"),
    ("负责的模块支撑日均 2 亿次请求", "负责模块的日常维护"),
    ("获得部门唯一的最佳新人奖", "获得部门新人培训结业证书"),
]
WEAK = [
    ("参与订单系统开发并负责跨部门协调、需求评审、上线复盘、风险跟踪、资源排期与供应商沟通", "参与订单系统开发"),
    ("参与知识库建设并推动多个业务团队接入、运营推广、培训宣讲、指标复盘与文档治理", "参与知识库建设"),
    ("负责测试平台建设并设计完整的质量度量、改进体系、跨团队推广、培训与季度复盘机制", "负责测试平台建设"),
    ("参与推荐系统开发并完成特征体系、在线服务治理、容量评估、故障演练与效果复盘", "参与推荐系统开发"),
    ("负责数据管道维护并建立跨团队的数据质量运营、告警响应、根因分析与周报机制", "负责数据管道维护"),
]


def build() -> list[dict]:
    rows: list[dict] = []
    for index in range(20):
        text, source = SUPPORTED[index % len(SUPPORTED)]
        rows.append({
            "id": f"h{index + 1:03d}", "expected": "supported",
            "profile": source, "claim": text,
            "resume": {"projects": [{"name": "项目", "outcomes": [text]}]},
        })
    for index in range(20):
        text, source = UNSUPPORTED[index % len(UNSUPPORTED)]
        rows.append({
            "id": f"h{21 + index:03d}", "expected": "unsupported",
            "profile": source, "claim": text,
            "resume": {"projects": [{"name": "项目", "outcomes": [text]}]},
        })
    for index in range(10):
        text, source = WEAK[index % len(WEAK)]
        rows.append({
            "id": f"h{41 + index:03d}", "expected": "weak",
            "profile": source, "claim": text,
            "resume": {"projects": [{"name": "项目", "outcomes": [text]}]},
        })
    return rows


if __name__ == "__main__":
    target = Path(__file__).with_name("hallucination_cases.jsonl")
    rows = build()
    target.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} cases")
