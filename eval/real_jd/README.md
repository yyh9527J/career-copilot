# 真实 JD 匹配测评

这组测评只回答“当前岗位解析 + 匹配打分是否可用”，不把匹配分当成录用概率。

## 数据来源

- 原始素材来自用户提供的 18 个真实岗位文本，位于仓库外的 `真实岗位.txt`。
- 仓库只保留匿名化的 `candidate.json` 和 `jobs.sample.jsonl`；真实岗位整理后的
  `jobs.local.json` 默认不提交，避免把第三方招聘文本和公司信息直接公开。
- 简历照片和 OCR 结果包含个人信息，只保存在本地 `.tmp/`，不进入仓库。

## 运行

```bash
python eval/run_real_jd.py
python eval/run_real_jd.py --jobs eval/real_jd/jobs.sample.jsonl
python eval/run_real_jd.py --json
```

`jobs.local.json` 是由真实岗位文本整理出的结构化数组，字段为
`id/company/title/city/skills/responsibilities/requirements`。若要复现 18 个岗位的
结果，把整理后的文件放在该路径即可；没有该文件时用 sample 做流程冒烟。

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
