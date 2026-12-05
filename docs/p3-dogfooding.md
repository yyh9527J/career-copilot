# P3 dogfooding 记录

日期：2026-12-05  
环境：本地 Windows，`DEMO_MODE=1`，无 API Key，示例候选人，3 个虚构岗位。

## 测试路径

1. `POST /run`，描述“AI 应用开发 实习”，profile 为空（使用 demo 候选人）。
2. 生成 1 份定向简历并下载 PDF。
3. 标记 1 个岗位为“已投递”。
4. 查看 `/analytics/funnel`。

## 结果

```text
stage done jobs 3 resumes 1
quality 97 style 100 evidence 70
download 200 142638
{'window_days': 30,
 'events': {'search': 1, 'resume': 1, 'download': 1, 'applied': 1},
 'unique_sessions': 1,
 'conversion': {'search_to_resume': 1.0, 'resume_to_download': 1.0, 'resume_to_applied': 1.0},
 'empty': False}
```

## 结论

- 零 Key 主流程可用：搜索 → 生成 → 下载 → 投递反馈 → 漏斗统计闭环。
- 漏斗只记录事件名和 session id，不记录搜索词、简历内容、联系方式。
- 这是开发者自测，不是真实用户数据；P3 的“10–20 位用户、5 次访谈”尚未完成。
- 样例 Quality 97 / Style 100 是 demo 数据，不代表真实简历质量；同一轮 live 18 JD 的平均质量是 82.2。
