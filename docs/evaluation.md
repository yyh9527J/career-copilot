# 评测方法与结果边界

这份文档说明 Career Copilot 目前怎么测、测了什么、哪些数字不能怎么用。所有真实简历、截图、OCR 原文和候选人材料都只留在本地，不进入仓库。

## 1. 离线单元与回归测试

```bash
python -m pytest -q
ruff check career_copilot web eval tests cli.py
```

测试覆盖关键词确认、搜索去重/来源分级、JD 结构化、匹配分与适配门禁、简历生成清洗、证据台账、质量/写法审计、模板解析、PDF/DOCX 导出、会话隔离、投递反馈、JD 导入和演示模式。

这些测试保证「行为不回归」，不代表生成内容一定好。

## 2. 合成 golden cases

`eval/run_eval.py` 使用 4 个合成 case，检查：

- 必备结构是否存在；
- JD 关键词覆盖；
- 量化指标数量；
- 重复 bullet、空泛职责；
- 技能墙、超长 bullet、第一人称、写法分。

另有 `eval/style_cases.jsonl` 两个紧凑案例，专门锁定写法上限。

**边界**：合成 case 只验证规则，不证明真实岗位上的写作质量。

## 3. 真实 JD 离线匹配

数据：18 个真实岗位，匿名固定候选人。运行：

```bash
python eval/run_real_jd.py
```

指标：`score_match` 的技能/城市/薪资/经验四维分、技术覆盖、结论分布、岗位族分布、高频缺失技能。

结果（2026-12）：

- 平均 34.9 / 中位 35 / 区间 9–72；
- 1 可投、1 谨慎、16 不建议投；
- 最高：测试开发 72（技术覆盖 74%）；
- 高频缺口：大模型 10、算法 10、LLM 8、深度学习 5、Linux 4、PyTorch 4。

**这不是录用概率**，而是「现有素材与这批岗位的要求差多远」的地图。候选人只有一个，且为匿名 fixture，不能外推到所有求职者。

## 4. 真实模型生成

用真实 DeepSeek 对 18 个岗位各生成一份简历（单候选人，结构修复前）。重新审计结果：

| 指标 | 数值 |
|---|---|
| 成功 | 18/18 |
| 质量分 | 平均 82.2，区间 62–92 |
| 写法分 | 平均 90.3 |
| 证据分 | 平均 81.1 |
| JD 技能覆盖 | 平均 30%，区间 0–50% |
| 适配分布 | 适合投 0 / 可投 1 / 谨慎投 8 / 不建议投 9 |

运行：

```bash
python eval/run_live_benchmark.py \
  --outputs .tmp/live_eval18 \
  --jobs eval/real_jd/jobs.local.json \
  --candidate eval/real_jd/candidate.json
```

**边界**：

- 这 18 份是加适配门禁/证据台账之前生成的，当前代码重新审计，不是重新生成；
- 只有 1 位候选人；
- 质量分衡量结构、量化、空泛措辞和写法，不衡量「这份简历是否值得投」；
- 证据分是词面覆盖 + 数字/强表述规则，不是语义蕴含；
- 低分岗位仍能生成漂亮简历，说明「写得像样」和「匹配」是两件事。

## 5. 适配门禁

`fit_gate.py` 把匹配结果翻译成 `适合投 / 可投 / 谨慎投 / 不建议投`。低分或技术覆盖不足默认拦截生成，用户确认后可强制生成。

门禁的 precision/recall 还没有人工标注集，因此当前只把它当「防明显错配」的保守规则，不作为科学分类器宣传。

## 6. 证据台账

`evidence.py` 把经历/项目 bullet 拆成 claim，对回用户素材：

- 数字必须能在素材中找到；
- `主导/独立/从 0 到 1/负责人/大幅/显著/翻倍` 等强表述单独标风险；
- 覆盖率低于阈值标 `weak`，数字缺失或强表述无依据标 `unsupported`。

它降低「模型顺手编数字」的概率，但不能证明每条业务结果真实；投递前仍需本人核对。

## 7. 检索消融（合成回归集）

`eval/retrieval_cases.jsonl` 有 50 条用例（10 个角色族 × 5 种问法），每条 10 个项目档案、3 个相关项目。运行：

```bash
python eval/run_retrieval_eval.py --compare
```

当前结果（2026-12）：

| 模式 | Recall@5 | MRR | nDCG@5 |
|---|---|---|---|
| BM25 + 技能（默认） | 0.80 | 1.00 | 0.802 |
| + 哈希 embedding | 0.78 | 1.00 | 0.786 |

**关键结论**：离线哈希向量不是语义模型，加入后反而下降；因此生产默认仍用 BM25 + 技能，embedding 只在显式 `--mode hybrid` 或配置真实 embedding 时启用。没有真实 embedding 的增益，就不把它写成“混合检索提升”。

**边界**：用例是合成的角色族回归集，不是 50 条人工标注真实 JD；项目档案也是模板化文本。它只能证明“检索改动是否退化”，不能当招聘准确率。

## 8. 证据核验与 LLM judge

`eval/hallucination_cases.jsonl` 50 条合成 claim（20 supported / 10 weak / 20 unsupported），运行：

```bash
python eval/run_hallucination_eval.py
```

当前账本在合成集上 accuracy 1.0、unsupported precision/recall 1.0。**这是合成规则回归，不是真实简历上的准确率**；真实简历含 PII，未入库。

`eval/llm_judge.py` 提供四维 rubric 与 Spearman 计算；`eval/run_judge.py` 需要真实模型 key。`eval/judge_calibration.jsonl` 有 30 条样本，但 `labeler` 全部是 `synthetic`，只能验证解析/排序链路，**不能声称与人类评分一致**。真实人工校准仍未完成。

## 9. 还没做的评测

- 多候选人、多岗位族的分层评测；
- 人工双评 + 一致性系数；
- 真实 50 JD 的项目级相关性标注与真实 embedding 对比；
- 人工评分版 judge 校准（当前只有 synthetic 链路）；
- 公网演示的真实用户漏斗。

这些是 P3/后续工作，不应在 README 里提前写成已完成。
