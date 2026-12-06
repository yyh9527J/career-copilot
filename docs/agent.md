# Agent 能力与可观测性

这一层不是为了把项目包装成“多智能体”，而是让简历生成从一条固定流水线，变成可解释、可中止、可恢复、可度量的工作流。

## 工具

`career_copilot/tools.py` 暴露 5 个 LangChain `StructuredTool`：

| 工具 | 作用 |
| --- | --- |
| `search_jobs` | 按关键词搜索岗位，返回标题、公司、链接、匹配分 |
| `fetch_jd` | 抓取岗位正文，失败返回空字符串 |
| `retrieve_projects` | 从用户项目素材中按相关度取项目 |
| `audit_resume` | 审计当前简历的质量、证据分和警告 |
| `generate_resume` | 为当前选中的岗位生成定向简历 |

工具通过闭包绑定当前 `CareerService`，不把用户资料写进全局状态。

## 条件路由

`career_copilot/graph.py` 在 JD 解析后增加 `check_fit` 节点：

- `enforce_fit=True` 且所有岗位都被适配门禁判定为 `blocked`：走 `blocked` 分支，直接结束，不消耗生成额度；
- 其他情况：继续 `match_and_write → audit`。

默认 `enforce_fit=False`，保持原有行为；Web 目前仍使用单岗位门禁，流水线级门禁可按需开启。

## 审计 → 修复循环

生成后进入 `audit` 节点，用 `audit_resume` 工具检查第一份简历：

- 质量分 `< 80`，或证据分在 `0–60` 之间：进入 `repair`；
- `repair` 用 `generate_resume` 工具带审计警告重新生成，然后回到 `audit` 复查；
- 最多修复 `2` 轮，之后无论分数如何都继续导出，避免无限循环；
- 审计/修复抛错时保留原稿并写 warning，不阻塞导出。

这是有界、确定性的“生成 → 审计 → 修复”循环，工具在生产路径被真实调用；但不是让模型自由选择工具的自主 Agent，也不是多智能体。

图支持 `checkpointer` 与 `interrupt_before`。传入 `MemorySaver` 并设置 `interrupt_before=["match_and_write"]`，可以停在生成前，人工确认后以 `graph.invoke(None, config=...)` 恢复。

## 结构化输出

`career_copilot/structured.py` 用 Pydantic 约束 JD 与匹配结果：

- 优先 `llm.with_structured_output(schema)`；
- 校验失败时把错误反馈给模型，重试一次；
- 仍失败返回 `None`，`parse_jd` 继续走原有 JSON/规则兜底，不阻塞主流程。

## 运行指标

`career_copilot/observability.py` 把每次生成写入 SQLite：

- `trace_runs`：状态、耗时、token、成本、输入/输出摘要；
- `trace_spans`：节点级耗时。

`GET /metrics` 返回最近 100 次运行的成功率、p50/p95、平均 token/成本和按节点聚合；`TraceStore.metrics()` 也可直接调用。

## SSE

`POST /resume/stream` 与 `POST /resume` 请求体相同，返回 `text/event-stream`：

```
event: start
data: {"session_id": "..."}

event: done
data: { ... 与 /resume 相同的 RunResponse ... }
```

当前实现是“先 start，再同步生成，最后 done/error”，不是逐 token 流；后续可把节点 span 作为 progress 事件推送。

## 降级与边界

- 模型不支持结构化输出、超时、坏 JSON：结构化层返回 `None`，JD 解析回退规则；
- 搜索为空、抓取失败、项目为空：保持原有兜底，不编造；
- 适配门禁只做“值不值得生成”的粗筛，不替代人的判断；
- trace 写入失败不影响主流程；
- 尚无分布式 trace、Prometheus 导出和多租户隔离。
