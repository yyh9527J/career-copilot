#!/usr/bin/env python3
"""运行离线评测：python eval/run_eval.py [--cases eval/cases.jsonl] [--json]."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from career_copilot.evaluation import format_report, load_cases, run_evaluation  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Career Copilot 离线评测")
    parser.add_argument("--cases", default=str(ROOT / "eval" / "cases.jsonl"))
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--min-pass-rate", type=float, default=0.8)
    args = parser.parse_args()

    summary = run_evaluation(load_cases(args.cases))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_report(summary))
    return 0 if summary["pass_rate"] >= args.min_pass_rate else 1


if __name__ == "__main__":
    raise SystemExit(main())
