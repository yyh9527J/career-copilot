# Career Copilot

> 从「找岗位」到「生成一份有事实依据、可投递的定制简历」的本地优先 AI 求职工作台。

[![CI](https://github.com/yyh9527J/career-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/yyh9527J/career-copilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)

![Career Copilot 工作台](docs/assets/demo-home.png)

![演示：搜索岗位 → 生成简历](docs/assets/demo.gif)

**它不是一个「让大模型直接编简历」的套壳。** 项目把岗位搜索、完整 JD 解析、匹配门禁、事实清洗、项目素材、模板解析、PDF/DOCX 渲染和逐条证据核对拆成独立模块，并用测试固定关键行为。

- **先判断值不值得投，再生成**：低匹配岗位默认给「不建议投」，不会批量产出漂亮但明显不匹配的简历。
- **每条 claim 都能回到素材**：数字、强表述、技能会进入证据台账，缺依据时标为「待核对」，不悄悄编造。
- **零 Key 也能跑**：`DEMO_MODE=1` 使用固定虚构数据走通搜索 → 生成 → 下载，方便演示和录屏。

> 在线 Demo：<https://career-copilot-auto-360766-7-1552142281.sh.run.tcloudbase.com>（零 Key，`DEMO_MODE=1`）。本地运行方式见 [部署文档](docs/deployment.md)。

---

## 30 秒跑起来

```bash
git clone https://github.com/yyh9527J/career-copilot.git
cd career-copilot
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
DEMO_MODE=1 python -m uvicorn web.main:app --host 127.0.0.1 --port 8010
```

打开 <http://127.0.0.1:8010>，直接点「搜索岗位」即可；演示数据会明确标注为「离线演示」。

接入真实模型与搜索：

```bash
cp .env.example .env
# 至少填写 DEEPSEEK_API_KEY；搜索可填 BOCHA_API_KEY / TAVILY_API_KEY / SERPER_API_KEY
python -m uvicorn web.main:app --host 127.0.0.1 --port 8010
```

---

## 为什么不是「又一个简历生成器」

| 常见做法 | Career Copilot |
|---|---|
| 把 JD 和简历丢给模型，直接生成 | 先做技能/城市/薪资/学历匹配，低匹配默认拦截 |
| 模型说「精通 Java」就写进去 | 技能、数字、强表述逐条对回用户素材；缺证据标为待核对 |
| 所有岗位共用一份简历 | 按岗位选 8 类版式，技术岗另有真实公司 Logo 与品牌色标题条 |
| 搜索只调一个网页 API | 多查询扩展 + 正规站点定向 + 去重 + 来源分级 + 站内搜索兜底 |
| 只有一段 prompt，没有回归 | 302 离线测试；4+2 个 golden cases；40 条真实 JD（18 校准 + 22 扩展）的离线基准 |
| Demo 需要先配 Key | `DEMO_MODE=1` 固定数据跑通完整流程，无 Key、无外网 |

---

## 评测结果（先看边界）

### 真实 JD 离线匹配（18 个岗位，匿名固定候选人）

| 指标 | 结果 |
|---|---|
| 平均匹配分 / 中位 | 34.9 / 35（区间 9–72） |
| 适配结论 | 1 可投 / 1 谨慎 / 16 不建议投 |
| 最高 | 测试开发实习生 72（技术覆盖 74%） |
| 高频缺口 | 大模型 10、算法 10、LLM 8、深度学习 5、Linux 4、PyTorch 4 |

这组数字说明候选人与岗位族的**需求缺口**，不是录用概率。完整的匿名报告见 [`docs/real_jd_report.md`](docs/real_jd_report.md)。

### 真实模型生成（18 个岗位，单候选人，修复结构问题前）

| 指标 | 结果 |
|---|---|
| 生成成功率 | 18/18 |
| 质量分 | 平均 82.2，区间 62–92 |
| 写法分 | 平均 90.3 |
| 证据分 | 平均 81.1 |
| JD 技能覆盖 | 平均 30%（0–50%） |
| 适配分布 | 适合投 0 / 可投 1 / 谨慎投 8 / 不建议投 9 |

结论：**结构和写法已经不是主要瓶颈，岗位匹配与证据密度才是。** 因此后续优先级是适配门禁、证据台账、检索与评测，而不是继续堆 prompt。

评测方法、样本和局限见 [`eval/README.md`](eval/README.md)、[`docs/evaluation.md`](docs/evaluation.md)。

---

## 核心能力

### 1. 两阶段搜索，不偷偷改词

用户先确认关键词，系统才搜索；搜索阶段不生成简历、不消耗简历 token。支持同义岗位扩展（AI 应用 → 大模型应用 / LLM 应用 / Agent 开发）和正规招聘站定向查询；召回不足时明确显示「搜索源只返回 X/Y」，并给出 BOSS、智联、牛客等站内搜索入口。

### 2. 完整岗位卡片与适配门禁

每张卡片包含公司、城市、薪资、经验、学历、技能、职责、要求、来源、匹配分、命中/缺失技能和投递状态。匹配分或技术覆盖过低时显示「不建议投」，默认不生成；用户确认后才允许强制生成。

### 3. 事实边界与证据台账

- 提示词限定事实来源；项目贡献默认不推断，必须由用户确认；
- 生成后清洗字段、数字、代码引用和链接；
- `evidence.py` 把经历/项目 claim 对回用户素材：数字缺出处、出现「主导/独立/从 0 到 1/大幅提升」等强表述时标为「待核对」；
- 质量闸门覆盖 JD 覆盖、量化指标、空泛职责、重复条目、一页可读性、技能墙、bullet 长度和第一人称；
- 缺失技能只进入投递建议，不写进正文。

### 4. 项目与模板都是素材

支持 GitHub / Gitee / 本地目录 / Demo 地址；提取 README、依赖、目录和代码片段，生成客观项目画像。模板支持 PDF、DOCX、Excel、图片和文本；图片通过 RapidOCR 读取；DOCX 支持 Jinja 占位符填充并保留原版式。

### 5. 8 类岗位样式

技术、金融、体制内、咨询、产品、设计、传媒、学术 8 类版式规则。技术岗使用真实公司 Logo + 品牌色标题条；其余类型使用黑白、细线、留白或表格式栏目。当前完整落地的是字号、行距、标题、配色、Logo 条和链接；体制内表格/证件照、严格一页裁切、学术跨页仍是已知边界。

### 6. JD 导入与可部署性

招聘平台没有公开岗位 API，支持粘贴 JD 正文，结构化后写入 SQLite，再直接匹配/生成。`POST /jd/import` 导入，`GET /jd/imported` 查看，`DELETE /jd/imported/{id}` 删除；可选 `APP_API_TOKEN` 保护写接口。提供 `Dockerfile` 和部署文档。

---

## 工作流

```text
用户描述 / 关键词
        │
        ▼
关键词解读（不联网） ──► 用户确认 / 编辑
        │
        ▼
岗位搜索 → 去重 → 来源分级 → 相关性排序
        │
        ▼
岗位卡片 + 完整 JD + 适配门禁
        │
        ├──► 项目地址解读
        ├──► 简历模板解析
        │
        ▼
用户背景 + 项目素材 + 模板 + JD
        │
        ▼
匹配分析 + 生成前澄清 + 亮点确认
        │
        ▼
简历生成 → 事实清洗 → 证据台账 → 质量闸门
        │
        ▼
PDF / DOCX / Markdown / JSON 导出
```

---

## 架构

```text
career_copilot/
├── config.py            统一配置（含 DEMO_MODE）
├── intent.py            关键词解读与确认
├── sources.py           搜索 provider 适配
├── trusted_sites.py     来源白名单、分级、链接校验
├── storage.py           SQLite 去重、投递状态、候选人隔离、JD 导入
├── jd.py                JD 抓取与结构化
├── jd_import.py         手动粘贴 JD 的导入与兜底解析
├── match_score.py       技能/城市/薪资/学历匹配与结论
├── fit_gate.py          生成前适配门禁
├── evidence.py          claim 级证据台账
├── live_benchmark.py    真实模型生成结果汇总
├── project.py           项目地址抓取与客观画像
├── template.py          简历模板解析
├── resume.py            简历生成、清洗、长度与亮点控制
├── style_profiles.py    8 类岗位样式路由
├── company_brand.py     公司 Logo、品牌色、标签配色
├── demo_data.py         零 Key 演示数据
├── exporters.py         Markdown / JSON / DOCX / PDF 渲染
├── service.py           搜索、准备、生成、导出的业务编排
├── graph.py             LangGraph 自动流水线（含审计 → 修复循环）
└── prompts.py           集中管理的提示词

web/                     FastAPI + 单页前端
tests/                   302 离线测试
eval/                    离线评测、真实 JD 基准、写法样本
```

技术栈：Python 3.11+、FastAPI + Uvicorn、LangGraph / LangChain、Pydantic Settings、SQLite（WAL）、ReportLab / python-docx / pdfplumber / openpyxl、pytest / ruff。

---

## API 概览

工具、条件路由、结构化输出、trace 与 SSE 的实现细节见 [Agent 与可观测性](docs/agent.md)。

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/health` | 健康检查；演示模式返回 `demo_mode: true` |
| `POST` | `/search` | 按确认关键词搜索岗位 |
| `POST` | `/prepare` | 生成前准备：经历候选、项目素材、澄清问题 |
| `POST` | `/resume` | 为选中岗位生成简历 |
| `POST` | `/resume/stream` | SSE 版生成：start / done / error |
| `GET` | `/metrics` | 运行成功率、p50/p95、token/成本、节点耗时 |
| `GET` | `/analytics/funnel` | 本机漏斗：搜索 → 生成 → 下载 → 投递 |
| `GET/POST` | `/jobs/feedback` | 查询 / 标记投递状态 |
| `POST` | `/jd/import` | 粘贴 JD 正文，结构化并保存 |
| `GET` | `/jd/imported` | 查看已导入 JD |
| `DELETE` | `/jd/imported/{id}` | 删除已导入 JD |
| `POST` | `/templates` | 上传并解析简历模板 |
| `GET` | `/company-logos/{file}` | 本地企业 Logo 资产 |
| `GET` | `/sessions/{id}/files/{name}` | 下载会话产物 |

```bash
curl -X POST http://127.0.0.1:8010/search \
  -H "Content-Type: application/json" \
  -d '{"description":"北京 后端开发 实习","keywords":"北京 后端开发 实习","search_limit":10}'
```

没有搜索结果时，也可以直接粘贴 JD 生成：

```bash
curl -X POST http://127.0.0.1:8010/jd/import \
  -H "Content-Type: application/json" \
  -d '{"title":"AI 应用开发实习生","company":"某公司","text":"岗位职责：...任职要求：..."}'

curl -X POST http://127.0.0.1:8010/resume \
  -H "Content-Type: application/json" \
  -d '{"session_id":"任意新 uuid","profile":"你的真实背景","jd_ids":[1],"mode":"targeted"}'
```

---

## 测试与评测

```bash
pip install -r requirements-dev.txt
python -m pytest -q                       # 302 tests
ruff check career_copilot web eval tests scripts cli.py

python scripts/check_public_demo.py       # 部署后验收公网 Demo
python eval/run_eval.py                   # 4 个合成 golden cases
python eval/run_eval.py --cases eval/style_cases.jsonl
python eval/run_real_jd.py                # 18 个真实 JD 的离线匹配（本地数据）
python eval/run_live_benchmark.py         # 汇总真实模型生成结果
```

GitHub Actions 在 Python 3.11 / 3.12 上跑 lint + 全量测试，见 [`.github/workflows/ci.yml`](.github/workflows/ci.yml)。

---

## 安全与隐私

- `.env`、`.env.*`、`*.pem`、`*.key`、数据库、导出目录、上传模板和临时文件均被 Git 忽略；
- 下载走会话白名单，不接受任意路径；
- 远程项目抓取有域名白名单，降低 SSRF 风险；
- 投递记录按候选人 key 隔离；
- 默认为本地单用户运行，不包含账号体系与多租户鉴权；公网部署请加登录代理、限流和 CSRF 防护。

清空浏览器里的测试资料：个人档案顶部「清空测试资料」，或访问 `http://127.0.0.1:8010/?reset=1`。这不会删除 `.env` 里的密钥。

---

## 已知边界

- 搜索质量依赖上游 provider；没有招聘平台官方 API，不能保证 BOSS 原生分页/全量召回；
- `demo` 模式只用于流程验证，岗位和候选人都是虚构数据，URL 指向站内搜索；
- 8 类样式目前完整落地的是字号、行距、标题、配色、Logo 标题条、链接与下划线；体制内表格/证件照、严格一页裁切、学术跨页控制仍需要专用模板渲染器；
- 证据核对是词面覆盖 + 数字/强表述规则，不是语义蕴含判定；低资源表述可能误报「待核对」；
- 18 个真实 JD 的在线生成只覆盖 1 位匿名候选人，不能外推成普遍质量；
- 简历中的数字与事实仍以用户素材为准，AI 补写的实现细节必须人工核对后投递。

---

## License

[MIT](LICENSE)
