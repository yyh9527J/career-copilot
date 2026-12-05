"""运行 judge 校准：需要真实模型 key，输出 Spearman 与逐条分数。

示例：`python eval/run_judge.py --limit 10`
注意：仓库内校准标签是 synthetic，结果只能验证链路，不能当人类一致性。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "eval") not in sys.path:
    sys.path.insert(0, str(ROOT / "eval"))

from llm_judge import judge_resume, spearman  # noqa: E402

from career_copilot.config import Settings  # noqa: E402
from career_copilot.llm import build_llm  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(ROOT / "eval" / "judge_calibration.jsonl"))
    parser.add_argument("--limit", type=int, default=30)
    args = parser.parse_args()
    rows = [json.loads(line) for line in Path(args.cases).read_text(encoding="utf-8").splitlines() if line.strip()][:args.limit]
    llm = build_llm(Settings())
    predicted, actual, details = [], [], []
    for row in rows:
        resume = {"summary": row["resume_excerpt"], "skills": [], "experience": [], "projects": []}
        scores = judge_resume(llm, row["jd"], resume)
        predicted.append(scores["average"])
        actual.append(float(row["human_score"]))
        details.append({"id": row["id"], "predicted": scores["average"], "human": row["human_score"], "scores": scores})
    print(json.dumps({
        "n": len(rows),
        "spearman": spearman(predicted, actual),
        "labeler": sorted({row.get("labeler", "") for row in rows}),
        "details": details,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
