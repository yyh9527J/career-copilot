"""生成 50 条合成检索评测用例（角色族 × 问法变体）。

这不是人工标注的真实 JD 集：真实 18 条 JD 在 `eval/real_jd/`，但没有项目级
相关性标签。这里用 12 个可解释的项目档案和 10 个角色族构造回归集，目的是
防止检索改动退化，而不是对外宣称“50 条真实标注”。README 会写清这一限制。
"""

from __future__ import annotations

import json
from pathlib import Path

PROJECTS = {
    "p_doc_agent": {
        "name": "文档问答 Agent",
        "one_liner": "基于 LangGraph 的多轮文档问答与引用溯源",
        "tech_stack": ["Python", "FastAPI", "LangGraph", "RAG", "SQLite"],
        "features": ["PDF/DOCX 解析", "混合检索", "引用定位", "多轮改写"],
        "metrics": ["召回率 86%", "首字延迟 1.2s"],
    },
    "p_job_agent": {
        "name": "求职市场 Agent",
        "one_liner": "岗位搜索、匹配评分与定制简历工作流",
        "tech_stack": ["Python", "LangGraph", "FastAPI", "SQLite", "pytest"],
        "features": ["岗位去重", "匹配评分", "证据账本", "简历生成"],
        "metrics": ["18 个真实岗位", "258 个测试"],
    },
    "p_rag": {
        "name": "企业知识库 RAG",
        "one_liner": "BM25 + 向量召回 + 重排的企业问答",
        "tech_stack": ["Python", "BM25", "Embedding", "Milvus", "FastAPI"],
        "features": ["chunk 切分", "混合召回", "重排", "引用"],
        "metrics": ["Top5 召回 91%"],
    },
    "p_fastapi_order": {
        "name": "订单服务",
        "one_liner": "FastAPI + MySQL 的订单与库存服务",
        "tech_stack": ["Python", "FastAPI", "MySQL", "Redis", "Docker"],
        "features": ["幂等下单", "库存扣减", "事务", "限流"],
        "metrics": ["P95 120ms"],
    },
    "p_go_gateway": {
        "name": "Go 网关",
        "one_liner": "高并发 API 网关与鉴权限流",
        "tech_stack": ["Go", "Gin", "Redis", "Docker", "K8s"],
        "features": ["JWT 鉴权", "令牌桶限流", "灰度路由", "链路日志"],
        "metrics": ["QPS 3000"],
    },
    "p_pytest_platform": {
        "name": "接口自动化平台",
        "one_liner": "pytest + Allure 的数据驱动接口测试平台",
        "tech_stack": ["Python", "pytest", "requests", "Allure", "Jenkins"],
        "features": ["用例参数化", "断言封装", "失败重试", "报告归档"],
        "metrics": ["覆盖 120 个接口"],
    },
    "p_data_pipeline": {
        "name": "离线数据管道",
        "one_liner": "Hive/Spark 日志清洗与指标聚合",
        "tech_stack": ["Python", "Spark", "Hive", "SQL", "Airflow"],
        "features": ["分区清洗", "指标聚合", "任务编排", "数据质量校验"],
        "metrics": ["日处理 2 亿行"],
    },
    "p_recsys": {
        "name": "推荐系统",
        "one_liner": "召回 + 排序的新闻推荐 baseline",
        "tech_stack": ["Python", "PyTorch", "Embedding", "Redis", "FAISS"],
        "features": ["双塔召回", "特征工程", "离线评估", "在线排序"],
        "metrics": ["Recall@20 0.42"],
    },
    "p_cv": {
        "name": "缺陷检测",
        "one_liner": "YOLO 工业缺陷检测与部署",
        "tech_stack": ["Python", "PyTorch", "OpenCV", "ONNX", "Docker"],
        "features": ["数据增强", "小目标检测", "模型导出", "边缘部署"],
        "metrics": ["mAP 0.78"],
    },
    "p_vue_dashboard": {
        "name": "运营数据看板",
        "one_liner": "Vue3 + TypeScript 的可视化后台",
        "tech_stack": ["TypeScript", "Vue", "ECharts", "Vite", "Node"],
        "features": ["权限路由", "图表联动", "大屏适配", "接口缓存"],
        "metrics": ["首屏 1.1s"],
    },
    "p_product_analytics": {
        "name": "增长实验分析",
        "one_liner": "A/B 实验设计与留存漏斗分析",
        "tech_stack": ["SQL", "Python", "Tableau", "A/B Test"],
        "features": ["指标定义", "实验分层", "显著性检验", "复盘报告"],
        "metrics": ["提升注册转化 8%"],
    },
    "p_auth": {
        "name": "统一认证中心",
        "one_liner": "OAuth2 + JWT 的单点登录服务",
        "tech_stack": ["Java", "Spring", "Redis", "MySQL", "OAuth2"],
        "features": ["授权码模式", "令牌刷新", "权限模型", "审计日志"],
        "metrics": ["接入 12 个系统"],
    },
    "p_ros": {
        "name": "移动机器人导航",
        "one_liner": "ROS2 激光建图与路径规划",
        "tech_stack": ["C++", "ROS2", "Python", "SLAM", "Linux"],
        "features": ["激光建图", "代价地图", "全局规划", "仿真测试"],
        "metrics": ["导航成功率 96%"],
    },
    "p_unity": {
        "name": "休闲游戏原型",
        "one_liner": "Unity 关卡与战斗原型",
        "tech_stack": ["C#", "Unity", "Shader", "Git"],
        "features": ["关卡编辑", "战斗状态机", "对象池", "性能优化"],
        "metrics": ["稳定 60 FPS"],
    },
}

FAMILIES = {
    "ai_app": (["p_doc_agent", "p_job_agent", "p_rag"], "AI 应用开发", ["Python", "LangGraph", "RAG", "FastAPI", "Agent"]),
    "backend": (["p_fastapi_order", "p_go_gateway", "p_doc_agent"], "后端开发", ["Python", "Go", "MySQL", "Redis", "FastAPI"]),
    "test": (["p_pytest_platform", "p_go_gateway", "p_doc_agent"], "测试开发", ["Python", "pytest", "接口测试", "自动化", "Linux"]),
    "data": (["p_data_pipeline", "p_recsys", "p_rag"], "数据开发", ["SQL", "Spark", "Hive", "Python", "数据仓库"]),
    "product": (["p_product_analytics", "p_job_agent", "p_vue_dashboard"], "产品经理", ["SQL", "A/B Test", "数据分析", "需求分析", "原型"]),
    "frontend": (["p_vue_dashboard", "p_product_analytics", "p_fastapi_order"], "前端开发", ["TypeScript", "Vue", "React", "ECharts", "Node"]),
    "algorithm": (["p_recsys", "p_cv", "p_data_pipeline"], "算法工程师", ["Python", "PyTorch", "推荐", "CV", "深度学习"]),
    "embodied": (["p_ros", "p_cv", "p_data_pipeline"], "具身智能", ["C++", "ROS2", "SLAM", "Linux", "路径规划"]),
    "game": (["p_unity", "p_cv", "p_go_gateway"], "游戏开发", ["C#", "Unity", "图形学", "C++", "性能优化"]),
    "security": (["p_auth", "p_go_gateway", "p_fastapi_order"], "安全开发", ["Java", "OAuth2", "JWT", "Redis", "鉴权"]),
}

VARIATIONS = [
    ("校招", "2027 届校园招聘，重视基础与项目落地"),
    ("实习", "日常实习，每周 4 天，能尽快到岗"),
    ("初级", "初级岗位，接受应届，强调工程习惯"),
    ("工程", "偏工程实现，要求能独立排障与上线"),
    ("业务", "偏业务场景，要求理解需求并做取舍"),
]


def build() -> list[dict]:
    cases = []
    for family, (relevant, title, skills) in FAMILIES.items():
        for index, (suffix, note) in enumerate(VARIATIONS, start=1):
            distractors = [key for key in PROJECTS if key not in relevant][:7]
            cases.append({
                "id": f"ret-{family}-{index:02d}",
                "family": family,
                "jd": {
                    "title": f"{title}{suffix}",
                    "skills": skills,
                    "responsibilities": [note, f"参与{title}相关功能的设计、实现与复盘"],
                    "requirements": ["本科及以上", "有可展示的项目或实习经历"],
                },
                "projects": [PROJECTS[key] | {"id": key} for key in relevant + distractors],
                "relevant": relevant,
            })
    return cases


if __name__ == "__main__":
    target = Path(__file__).with_name("retrieval_cases.jsonl")
    rows = build()
    target.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} cases to {target}")
