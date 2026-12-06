#!/usr/bin/env python3
"""把用户提供的真实岗位文本整理成可复核的 jobs.local.json / label_template.csv。

源文件在仓库外，产物默认被 .gitignore 忽略，避免公开第三方招聘文本。
用法：
    python scripts/parse_real_jds.py --source "C:/.../真实岗位.txt"
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

# 标题里可能还有一层括号，例如“医疗ai研发实习生（llm/agent方向）”。
HEADER = re.compile(
    r"^((?:.+?)(?:有限公司|有限责任公司|合作企业)|字节跳动)\s*（(.+)）\s*$"
)
CITY_NAMES = ("北京", "上海", "广州", "深圳", "杭州", "南京", "成都", "武汉", "西安", "苏州", "天津", "宁波", "重庆", "长沙", "合肥", "厦门")

# 词表故意比运行时 SKILL_PATTERNS 宽：真实 JD 大量出现 Agent/RAG/LLM 等词。
SKILL_PATTERNS: dict[str, str] = {
    "Python": r"\bpython\b",
    "Java": r"\bjava\b(?!script)",
    "JavaScript": r"\bjavascript\b|\bjs\b",
    "TypeScript": r"\btypescript\b",
    "Go": r"\bgolang\b|\bgo\s*语言\b",
    "C++": r"c\+\+",
    "SQL": r"\bsql\b",
    "MySQL": r"\bmysql\b",
    "PostgreSQL": r"\bpostgresql\b|\bpostgres\b",
    "MongoDB": r"\bmongodb\b",
    "Redis": r"\bredis\b",
    "Docker": r"\bdocker\b",
    "Kubernetes": r"\bk8s\b|\bkubernetes\b",
    "Git": r"\bgit\b",
    "Linux": r"\blinux\b",
    "React": r"\breact\b",
    "Vue": r"\bvue\b",
    "Next.js": r"next\.?js",
    "Node.js": r"node\.?js",
    "FastAPI": r"\bfastapi\b",
    "Flask": r"\bflask\b",
    "Django": r"\bdjango\b",
    "Spring": r"\bspring\b",
    "LangChain": r"\blangchain\b",
    "LangGraph": r"\blanggraph\b",
    "LlamaIndex": r"\bllamaindex\b",
    "RAG": r"\brag\b|检索增强",
    "Agent": r"\bagent\b|智能体",
    "Function Calling": r"function\s*calling|工具调用",
    "MCP": r"\bmcp\b",
    "Prompt Engineering": r"prompt\s*engineering|提示词工程|prompt",
    "LLM": r"\bllm\b|大模型|大语言模型",
    "PyTorch": r"\bpytorch\b",
    "TensorFlow": r"\btensorflow\b",
    "机器学习": r"机器学习",
    "深度学习": r"深度学习",
    "数据分析": r"数据分析",
    "评测": r"评测|评估|bad\s*case",
    "SSE": r"\bsse\b|server-sent",
    "WebSocket": r"\bwebsocket\b",
    "RESTful": r"restful|rest\s*api",
    "多模态": r"多模态|multimodal",
    "语音": r"语音|audio|asr|tts",
    "机器人": r"机器人|robot",
    "ROS": r"\bros\b",
    "强化学习": r"强化学习|reinforcement\s*learning",
}

REQ_MARKERS = (
    "任职要求", "岗位要求", "职位要求", "任职资格", "工作要求", "我们希望你",
    "你需要具备", "任职条件", "能力要求",
)
DUTY_MARKERS = (
    "岗位职责", "工作职责", "职位描述", "工作内容", "你将负责", "负责内容",
)
_REQ_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．]\s*)?(?:"
    + "|".join(REQ_MARKERS)
    + r")\s*(?:[（(][^）)]{0,20}[）)])?\s*[:：]?\s*$"
)
_DUTY_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．]\s*)?(?:"
    + "|".join(DUTY_MARKERS)
    + r")\s*(?:[（(][^）)]{0,20}[）)])?\s*[:：]?\s*$"
)
_REQ_SPLIT = re.compile(
    r"(?<=[。；;])\s*(?=(?:任职要求|岗位要求|职位要求|任职资格|工作要求|"
    r"我们希望你|你需要具备|任职条件|能力要求)\s*[:：]?)"
)


def _lines(text: str) -> list[str]:
    raw = [line.strip() for line in text.splitlines() if line.strip()]
    expanded: list[str] = []
    for line in raw:
        # 有些 JD 把职责和“任职要求”挤在同一行，先按句末标点拆开。
        parts = [part.strip() for part in _REQ_SPLIT.split(line) if part.strip()]
        expanded.extend(parts or [line])
    return expanded


def split_headers(lines: list[str]) -> list[tuple[int, str, str]]:
    result = []
    for index, line in enumerate(lines):
        match = HEADER.match(line)
        if match:
            result.append((index, match.group(1).strip(), match.group(2).strip()))
    return result


def section_text(lines: list[str]) -> tuple[list[str], list[str]]:
    """按“职责/要求”标记粗分；找不到要求标记时，前 60% 算职责。"""
    start = 0
    req_at = None
    for i, line in enumerate(lines):
        if _DUTY_HEADING.match(line):
            start = i + 1
        if _REQ_HEADING.match(line):
            req_at = i
            break
    if req_at is None:
        req_at = max(start, int(len(lines) * 0.6))
    duties = lines[start:req_at]
    reqs = lines[req_at + 1 :] if req_at < len(lines) else []
    return duties, reqs


def clean_bullets(lines: list[str]) -> list[str]:
    result = []
    for line in lines:
        text = re.sub(r"^[\d一二三四五六七八九十]+[、.．)）]\s*", "", line)
        text = re.sub(r"^[-•·*]\s*", "", text).strip()
        if 4 <= len(text) <= 300:
            result.append(text)
    return result


def extract_skills(text: str) -> list[str]:
    lowered = text.lower()
    return [
        name for name, pattern in SKILL_PATTERNS.items()
        if re.search(pattern, lowered, re.IGNORECASE)
    ]


def extract_city(text: str) -> str:
    return next((city for city in CITY_NAMES if city in text), "")


def extract_salary(text: str) -> str:
    match = re.search(r"\d+(?:\.\d+)?\s*[-~至到]\s*\d+(?:\.\d+)?\s*[kK千万]", text)
    return match.group(0) if match else ""


def extract_degree(text: str) -> str:
    # 招聘写“本科、硕士或博士”时，最低可投门槛是本科，不是博士。
    return next((degree for degree in ("大专", "本科", "硕士", "博士") if degree in text), "")


def is_ai_app(title: str, text: str) -> int:
    """按岗位名预判目标相关性；只做初筛，最终以人工 fit_label 为准。"""
    title_l = title.lower()
    if any(word in title_l for word in ("测试", "音频", "游戏", "具身", "机器人", "数据平台")):
        return 0
    if any(word in title_l for word in ("ai", "agent", "智能体", "大模型", "llm", "人工智能", "应用开发", "ai产品")):
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source",
        default=r"C:\Users\XZDFG\Desktop\新建文件夹 (2)\真实岗位.txt",
    )
    parser.add_argument("--out-dir", default="eval/real_jd")
    args = parser.parse_args()

    source = Path(args.source)
    text = source.read_text(encoding="utf-8-sig")
    lines = _lines(text)
    headers = split_headers(lines)
    if len(headers) < 10:
        raise SystemExit(f"只识别到 {len(headers)} 个岗位头，请检查源文本格式")

    jobs = []
    for n, (start, company, title) in enumerate(headers, 1):
        end = headers[n][0] if n < len(headers) else len(lines)
        body = lines[start + 1 : end]
        body_text = "\n".join(body)
        duties, reqs = section_text(body)
        jobs.append({
            "id": f"real-{n:02d}",
            "company": company,
            "title": title,
            "city": extract_city(f"{company} {title} {body_text}"),
            "salary": extract_salary(body_text),
            "degree": extract_degree(body_text),
            "skills": extract_skills(body_text),
            "responsibilities": clean_bullets(duties),
            "requirements": clean_bullets(reqs),
            "is_ai_app": is_ai_app(title, body_text),
        })

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs_path = out_dir / "jobs.local.json"
    jobs_path.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_path = out_dir / "label_template.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("id", "company", "title", "city", "is_ai_app", "fit_label", "skills", "notes"),
        )
        writer.writeheader()
        for job in jobs:
            writer.writerow({
                "id": job["id"],
                "company": job["company"],
                "title": job["title"],
                "city": job["city"],
                "is_ai_app": job["is_ai_app"],
                "fit_label": "",
                "skills": "、".join(job["skills"]),
                "notes": "",
            })

    print(f"jobs: {len(jobs)} -> {jobs_path}")
    print(f"labels: {csv_path}")
    for job in jobs:
        print(f"{job['id']} {job['title']} | {job['city'] or '-'} | {job['degree'] or '-'} | {'/'.join(job['skills'][:6])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
