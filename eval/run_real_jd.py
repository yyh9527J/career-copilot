#!/usr/bin/env python3
"""真实 JD 批量匹配：python eval/run_real_jd.py [--jobs ...] [--candidate ...]."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from career_copilot.real_jd_benchmark import (  # noqa: E402
    format_report,
    load_candidate,
    load_jobs,
    run_benchmark,
)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="真实 JD 批量匹配测评")
    parser.add_argument(
        "--jobs", default=str(ROOT / "eval" / "real_jd" / "jobs.local.json"),
        help="JSON/JSONL；本地原始 JD 默认不提交",
    )
    parser.add_argument(
        "--candidate", default=str(ROOT / "eval" / "real_jd" / "candidate.json"),
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读结果")
    parser.add_argument("--min-average", type=float, default=0.0,
                        help="平均分低于该值时返回非零，便于回归")
    args = parser.parse_args()

    jobs = load_jobs(args.jobs)
    summary = run_benchmark(jobs, load_candidate(args.candidate))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_report(summary))
    return 0 if summary["average"] >= args.min_average else 1


if __name__ == "__main__":
    raise SystemExit(main())
