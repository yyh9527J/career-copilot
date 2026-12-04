"""命令行入口：python cli.py "想找广州的 Java 后端校招" --profile profile.txt"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from career_copilot.graph import build_graph, run_pipeline
from career_copilot.intent import confirm_keywords, prepare_keywords
from career_copilot.llm import build_llm
from career_copilot.resume import resume_plain_text
from career_copilot.service import CareerService


def main() -> None:
    parser = argparse.ArgumentParser(description="岗位搜索 + JD 解读 + 定制简历")
    parser.add_argument("description", help="自然语言描述求职意向")
    parser.add_argument("--profile", required=True, help="用户背景文本文件（UTF-8）")
    parser.add_argument("--projects", nargs="*", default=[], help="项目地址列表（GitHub/Gitee/本地路径/Demo）")
    parser.add_argument("--template", default="", help="简历模板文件路径")
    parser.add_argument("--template-id", default="", help="内置模板 ID（如 tech_project）")
    parser.add_argument("--answers", default="", help="用户补充信息 JSON 文件或 JSON 字符串")
    parser.add_argument("--keywords", default="", help="已确认的关键词；提供后跳过自动解读并严格按它搜索")
    parser.add_argument("--limit", type=int, default=None, help="搜索结果条数")
    parser.add_argument("--freshness", default="", help="时间范围 noLimit/oneDay/oneWeek/oneMonth/oneYear")
    parser.add_argument("--output", default="exports/cli", help="输出目录")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出完整结果")
    args = parser.parse_args()

    profile_text = Path(args.profile).read_text(encoding="utf-8")
    try:
        llm = build_llm(__import__("career_copilot.config", fromlist=["load_settings"]).load_settings())
    except ValueError:
        llm = None

    from career_copilot.config import load_settings

    settings = load_settings()
    answers: dict = {}
    if args.answers:
        answer_path = Path(args.answers)
        if answer_path.is_file():
            answers = json.loads(answer_path.read_text(encoding="utf-8"))
        else:
            answers = json.loads(args.answers)

    # 关键词确认：--keywords 视为用户已确认；否则先解读并打印，非交互模式默认采用
    base_request = {}
    if args.limit is not None:
        base_request["limit"] = args.limit
    if args.freshness:
        base_request["freshness"] = args.freshness
    if args.keywords.strip():
        confirmed = confirm_keywords(args.keywords, args.description, settings, base_request)
        print(f"使用已确认关键词：{confirmed['query']}")
    else:
        prepared = prepare_keywords(args.description, llm, settings)
        confirmed = confirm_keywords(prepared["keywords"], args.description,
                                     settings, base_request) if base_request else prepared["request"]
        print(f"解读出的关键词：{confirmed['query']}（{prepared['source']}）")
        print("如需修改，请用 --keywords '你的关键词' 重新运行。")

    service = CareerService(settings, llm=llm, output_dir=args.output)
    graph = build_graph(settings, service, llm)
    state = run_pipeline(
        graph, args.description, profile_text,
        project_urls=args.projects, template_path=args.template,
        template_id=args.template_id, answers=answers,
        confirmed_request=confirmed,
    )

    # 有必须用户回答的问题时先列出，提示重新运行并传 --answers
    if state.get("questions"):
        print("以下问题需要你本人确认（AI 不能编造）：\n")
        for question in state["questions"]:
            print(f"  [{question['id']}] {question['field']}：{question['question']}")
            print(f"      原因：{question['reason']}")
        print("\n确认后可用 --answers '{\"字段名\":\"你的回答\"}' 重新运行。\n")

    if args.json:
        print(json.dumps({
            "query": state["request"]["query"],
            "mode": state.get("mode"),
            "matches": state.get("matches"),
            "stage": state.get("stage"),
        }, ensure_ascii=False, indent=2))
        return

    print(f"搜索词：{state['request']['query']}")
    print(f"模式：{state.get('mode', '')}")
    print(f"找到岗位：{len(state.get('jobs', []))} 个\n")
    for item in state.get("packages", []):
        print("=" * 60)
        print(item["jd"].get("title", "目标岗位"))
        print(f"匹配度：{item['match'].get('score', 0)}/100")
        print(resume_plain_text(item["resume"]))
    print("\n生成文件：")
    for name in sorted({f["name"] for f in state.get("files", [])}):
        print(f"  - {Path(args.output) / name}")


if __name__ == "__main__":
    main()
