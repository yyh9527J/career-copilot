"""汇总真实岗位 live 生成结果：

    python eval/run_live_benchmark.py \
      --outputs .tmp/live_eval18 \
      --jobs eval/real_jd/jobs.local.json \
      --candidate eval/real_jd/candidate.json \
      --report exports/live_jd_benchmark.md

默认数据是本机材料，已被 .gitignore 忽略；没有真实输出时只打印空汇总。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from career_copilot.live_benchmark import format_report, run_live_benchmark  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="真实岗位生成评测汇总")
    parser.add_argument("--outputs", default=".tmp/live_eval18")
    parser.add_argument("--jobs", default="eval/real_jd/jobs.local.json")
    parser.add_argument("--candidate", default="eval/real_jd/candidate.json")
    parser.add_argument("--report", default="exports/live_jd_benchmark.md")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    parser.add_argument("--min-quality", type=float, default=0, help="平均质量分下限")
    args = parser.parse_args()

    summary, results = run_live_benchmark(args.outputs, args.jobs, args.candidate)
    if args.json:
        print(json.dumps({"summary": summary, "results": results},
                         ensure_ascii=False, indent=2))
    else:
        report = format_report(summary, results)
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(report, encoding="utf-8")
        print(report)
        print(f"\n报告已写入 {args.report}")
    if summary["total"] and summary["avg_quality"] < args.min_quality:
        print(f"平均质量分 {summary['avg_quality']} 低于下限 {args.min_quality}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
