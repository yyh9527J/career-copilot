# 离线评测（golden cases）

目标：把“简历好不好”从主观感觉变成可重复的数字，方便改 prompt、检索或清洗逻辑后做回归。

## 指标

- **通过率**：所有显式检查（关键词、禁词、量化数、JD 覆盖、条目预算、项目召回）都通过才算通过。
- **quality score**：复用 `career_copilot.resume_quality.audit_resume` 的 0–100 分。
- **JD keyword coverage**：JD 技能在简历文本中的命中比例。
- **recall@3 / MRR**：从多个项目画像中召回人工标注的相关项目；用于验证 BM25 检索没有把最相关项目排掉。

## 运行

```bash
python eval/run_eval.py
python eval/run_eval.py --json
```

新增真实样本时，把一条 JSON 写进 `eval/cases.jsonl`，至少包含：

```json
{"id": "case-id", "jd": {"title": "...", "skills": ["..."]},
 "resume": {"summary": "...", "skills": ["..."], "experience": [], "projects": []},
 "expected": {"required_keywords": ["..."], "min_metric_count": 1,
              "min_keyword_coverage": 0.6, "max_bullets": 12},
 "projects": [{"name": "...", "features": ["..."]}],
 "relevant_projects": ["..."],
 "expected.min_recall_at_k": 1.0}
```

这是**离线、确定性**评测，不调用 LLM；它适合做回归门禁。要评估真实生成质量，先用 `/resume` 生成结果，把 `resume` 字段替换成真实 JSON，再运行同一套指标。

## 写法评测

`style_cases.jsonl` 是从真实简历样本提炼的紧凑写法回归集，额外检查：

- `max_skill_items`：技能栏是否变成“技能墙”；
- `max_jingtong`：无证据的“精通”是否过多；
- `max_bullet_chars`：单条 bullet 是否过长；
- `max_weak_starts`：是否大量以“负责/参与/协助”开头；
- `min_style_score`：`career_copilot.resume_style.audit_style` 的写法分。

```bash
python eval/run_eval.py --cases eval/style_cases.jsonl
```

真实样本分析见 `eval/real_resumes/README.md`；原始截图和 OCR 原文不提交。

## 当前样本

`cases.jsonl` 包含 4 个合成样本，覆盖后端、Agent、前端、数据分析四类岗位；`style_cases.jsonl` 包含 2 个紧凑写法样本。它们只用于回归，不代表真实用户数据。

## 检索、证据与 judge（P2）

```bash
python eval/run_retrieval_eval.py --compare
python eval/run_hallucination_eval.py
python eval/run_judge.py --limit 30   # 需要真实模型 key
```

- `retrieval_cases.jsonl`：50 条**合成**角色族用例，10 个项目/条，3 个相关；指标 Recall@5 / MRR / nDCG@5。默认 BM25+技能；`hybrid` 加离线哈希向量。当前哈希向量没有提升，故生产默认不启用。
- `hallucination_cases.jsonl`：50 条**合成** claim（20 supported / 10 weak / 20 unsupported），验证证据账本的判定与混淆矩阵。
- `judge_calibration.jsonl`：30 条**合成**评分，`labeler=synthetic`；只能验证解析和 Spearman 链路，不是人类一致性。
- `llm_judge.py`：四维 rubric（相关性/事实性/具体性/可读性）+ 1–5 分 + JSON 解析。

这些文件都不能对外宣称是“真实标注集”；真实简历/截图/OCR 仍只留在本地。
