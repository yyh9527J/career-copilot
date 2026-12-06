# 真实 JD 匹配测评

这组测评只回答“当前岗位解析 + 匹配打分是否可用”，不把匹配分当成录用概率。

## 数据来源

- 原始素材来自用户提供的 40 个真实岗位文本（18 条校准 + 22 条扩展），位于仓库外的 `真实岗位.txt`。
- 另有 10 条 B 集、10 条 C 集、10 条 D 集和 10 条早期诊断集，均为公开页/用户截图整理，原始文本只在本地。
- 仓库只保留匿名化的 `candidate.json` 和 `jobs.sample.jsonl`；真实岗位整理后的
  `jobs.local.json` 默认不提交，避免把第三方招聘文本和公司信息直接公开。
- 简历照片和 OCR 结果包含个人信息，只保存在本地 `.tmp/`，不进入仓库。

## 运行

```bash
python eval/run_real_jd.py
python eval/run_real_jd.py --jobs eval/real_jd/jobs.sample.jsonl
python eval/run_real_jd.py --json
```

`jobs.local.json` / `jobs.all40.json` 是由真实岗位文本整理出的结构化数组，字段为
`id/company/title/city/skills/responsibilities/requirements`。可用仓库内的解析脚本
从仓库外源文件重建（先把 `--source` 换成你的本地路径）：

```bash
python scripts/parse_real_jds.py --source "C:/path/to/真实岗位.txt"
```

脚本还会生成 `label_template.csv`（含 `id/company/title/city/is_ai_app/fit_label/skills/notes`），
供人工逐条确认 `fit_label`：`可投` = 背景匹配、会投；`谨慎` = 有 gap 但可尝试；
`不建议` = 方向/硬条件不符。
标注前先读 [LABELING.md](LABELING.md)，并固定参照候选人；仓库里的 `candidate.json` 是样本“李同学”，不是你的真实简历。`is_ai_app` 只是按岗位名的初筛，不是最终标签。
两份文件都只保存在本地，不提交。
若要复现 40 个岗位的结果，把整理后的 `jobs.local.json` 放在该路径即可；没有该文件时用
sample 做流程冒烟。

## 指标

- `score`：`match_score.score_match` 的结构化分数（技能证据、城市、薪资、经验/学历）。
- `tech_coverage`：JD 技能被候选人项目或自述覆盖的比例。
- `lexical_score`：旧的纯词面匹配，用于对照，不作为主分。
- `missing_skills`：必备技能缺口；`missing_top` 是跨岗位高频缺口。

## 已知限制

- 岗位文本是截图/页面复制，技能抽取依赖词表，长句断行会产生碎片；这本身也是
  需要继续改的解析问题。
- 真实生成质量还需要接模型跑 live 简历，再用 `evaluation.py` 和 `resume_style.py`
  审计；当前离线基准不能替代人工评审。
- 40 条已参与结构修复，D 集已参与可迁移/核心栈设计；它们都不是干净留出集。对外只能引用
  “40 条真实 JD + 方向/学历/届别门控 + 若干轮诊断”，不能把单轮一致率写成泛化准确率。
