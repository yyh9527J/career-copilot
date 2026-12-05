# Career Copilot

> 从“找岗位”到“生成可投递简历”的本地优先 AI 求职工作台。

Career Copilot 把求职流程里最耗时的几件事串成一个闭环：**确认搜索方向 → 从正规招聘来源召回岗位 → 读完整 JD → 结合真实经历做匹配 → 生成针对岗位的简历 → 导出 PDF/DOCX**。

它不是“让大模型直接编一份简历”的套壳工具。项目把**岗位搜索、事实边界、项目解读、模板解析、版式渲染、投递反馈**拆成独立模块，并用测试固定关键行为，尽量让 AI 的输出可核对、可修改、可交付。

> 项目包含完整的 Web 工作台、搜索链路、事实约束、模板解析与 PDF/DOCX 导出；界面与简历样式的截图请在本地启动后查看。

---

## 为什么做这个项目

求职时真正麻烦的不是“写一段自我介绍”，而是：

- 搜到的岗位散落在不同平台，链接、公司、JD 经常对不上；
- 同一份简历投所有岗位，匹配度低；
- 让 AI 改简历，很容易为了贴合 JD 编造经历、技能和数字；
- 不同岗位要有不同版式：技术岗、金融岗、设计岗、体制内简历的规则完全不同；
- 改完还要导出、命名、归档、记录投递状态。

Career Copilot 的目标是把这些环节做成一个**可运行的本地工作台**，而不是一段提示词。

---

## 核心能力

### 1. 两阶段搜索，不偷偷改词

- 用户输入求职描述，系统先解读出候选关键词；
- 用户确认/修改后才真正搜索；
- 搜索阶段不生成简历，不消耗简历生成 token。

### 2. 正规来源优先，链接可追溯

- 支持 BOSS直聘、智联、牛客、实习僧、猎聘、前程无忧、拉勾、大厂校招等来源分级；
- 每条岗位带完整出处链接；
- 区分岗位详情、讨论页、公司页、聚合页，避免“打开岗位原文”跳到无关页面；
- 链接失效时提供站内搜索兜底。

### 3. 完整岗位卡片，不是一张表

每张岗位卡片包含：

- 公司、城市、薪资、经验、学历；
- 技能要求、岗位职责、任职要求；
- 来源站点、发布时间、匹配分；
- 匹配命中的技能与缺失项；
- 投递/忽略/已准备状态；
- 同义岗位查询扩展：AI应用开发会自动补查大模型应用开发、LLM应用开发、Agent开发等叫法；
- 召回不足时提供 BOSS/智联/牛客等站内搜索入口，不会把“搜索源只返回 6 条”说成 15 条。

### 4. 项目与模板都能作为素材

- 支持 GitHub / Gitee / 本地目录 / Demo 地址；
- 提取 README、依赖、目录结构、代码片段，生成客观项目画像；
- 支持 PDF、DOCX、Excel、图片、文本简历模板，提取章节与字段；
- 图片模板通过 RapidOCR 读取，不再只能提示“需要 OCR”；
- DOCX 模板支持 Jinja 占位符填充：`{{ name }}`、`{{ summary }}`、`{% for e in experience %}{{ e.company }}{% endfor %}`，有占位符时优先保留原模板版式；
- 模板只提供结构，不把模板里的示例内容写进用户简历。

### 5. 防幻觉，而不是“让 AI 自由发挥”

- 提示词限定事实来源；
- 项目贡献默认不推断，必须由用户确认；
- 缺失技能只进入「投递前建议」，不写进正文；
- 生成后做字段、数字、代码引用清洗；
- 允许 AI 补写实现细节时，明确标记为待用户核对；
- 生成后质量闸门：JD 技能覆盖、量化指标、空泛职责、重复条目、一页可读性；
- 证据台账：把每条经历/项目 claim 对回用户原始素材，数字缺少出处、出现“主导/独立/大幅提升”等强表述时标记为「待核对」，并展示在质量面板；
- 适配门禁：匹配分或技能覆盖过低时，岗位卡片直接给「不建议投」，默认不生成；用户确认后才允许强制生成，避免产出“写得很漂亮但明显不匹配”的简历。

### 6. 8 类岗位样式系统

根据不同岗位方向选择不同版式规则：

| 类型 | 样式方向 |
|---|---|
| 技术类 | 白底、低饱和蓝、单栏、Logo 公司标题条 |
| 金融财务审计 | 黑白、克制、黑色标题 + 细线 |
| 体制内/公务员 | 表格式栏目、黑白、极浅灰表头 |
| 咨询/战略 | 黑白、一页、大留白 |
| 产品/运营 | 黑白 + 单一主色、五级层级 |
| 设计类 | 白底 + 单一主色、网格与字重层级 |
| 传媒/内容 | 白底 + 单一主色、作品与链接 |
| 学术科研 | 纯黑白、可多页、无装饰 |

技术类简历的公司行使用真实品牌 Logo + 浅色标题条，底色、边框、分隔符由 Logo 主色派生。

### 7. 投递状态按候选人隔离

- 已投递 / 不感兴趣 / 已准备；
- 状态按「姓名 + 手机号 + 邮箱」生成的候选人 key 隔离；
- 换人查询时，不会继承上一个人的投递记录；
- 搜索时可选择是否隐藏已投递/已忽略岗位。

### 8. 多格式导出

- 岗位报告：CSV / JSON / Markdown / Excel；
- 简历：Markdown / JSON / DOCX / PDF；
- 下载文件名自动带上岗位与公司，避免同名覆盖。

### 9. 离线评测与混合检索

- `eval/` 提供可重复的 golden cases：检查关键词、禁词、量化数、JD 覆盖、条目预算与项目召回；
- 运行 `python eval/run_eval.py` 即得到通过率、平均质量分、coverage、recall@3、MRR；
- 当前 4 个合成样本覆盖后端 / Agent / 前端 / 数据分析，基线为 4/4 通过、recall@3 100%、MRR 0.88；
- `style_cases.jsonl` 增加 2 个紧凑写法样本，单独检查技能墙、过度“精通”、bullet 长度、弱动词与写法分；
- 写法规则从 12 份真实简历样本中校准（只保留聚合结论，原始截图不入库）：`eval/real_resumes/`；
- 项目检索从纯 BM25 升级为 **BM25 + JD 技能精确命中** 的混合排序，减少“技术栈明明匹配但被长文本挤掉”的情况；
- 这是离线、确定性评测，不调用 LLM，适合做 prompt / 检索 / 清洗改动的回归门禁。真实生成样本可按 `eval/README.md` 替换 `resume` 字段。

### 10. JD 导入与可部署性

- 招聘平台没有公开岗位 API，支持把手上的 JD 正文直接粘贴导入，结构化后写入 SQLite，避免只依赖网页搜索召回；
- `POST /jd/import` 接收公司、岗位名和正文，自动抽取职责、要求、技能；`GET /jd/imported` 查看，`DELETE /jd/imported/{id}` 删除；
- 可选 `APP_API_TOKEN`：非空时写接口要求 `X-API-Token`，默认留空以保持本地零配置；
- 提供 `Dockerfile`、`.dockerignore` 与 [`docs/deployment.md`](docs/deployment.md)，数据、上传和导出统一挂载到 `/data`；
- 仍是单用户数据模型，没有账号体系；公网部署需在外层加登录代理，详见部署文档。

---

## 快速开始

### 环境

- Python 3.11+
- Windows / macOS / Linux
- 可选：真实搜索 API、LLM API

### 安装

```bash
git clone https://github.com/yyh9527J/career-copilot.git
cd career-copilot
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements-dev.txt
```

### 配置

```bash
cp .env.example .env
```

至少配置：

```env
DEEPSEEK_API_KEY=your-key
BOCHA_API_KEY=your-search-key
SEARCH_PROVIDER=auto
```

完整变量见 [.env.example](.env.example)。真实密钥只放在 `.env`，`.env` 已被 Git 忽略。

### 启动

```bash
python -m uvicorn web.main:app --host 127.0.0.1 --port 8010
```

打开 `http://127.0.0.1:8010`。

也可以使用：

```bash
# Windows
start.bat

# 开发热重载
start.bat --reload
```

### 测试

```bash
python -m pytest -q
python -m ruff check career_copilot web tests cli.py
```

当前测试结果：**258 passed**。

---

## 工作流

```text
用户描述 / 关键词
        │
        ▼
关键词解读（不联网）
        │  用户确认 / 编辑
        ▼
岗位搜索 ──► 去重 ──► 来源分级 ──► 相关性排序
        │
        ▼
岗位卡片 / 完整 JD
        │
        ├──► 项目地址解读
        ├──► 简历模板解析
        │
        ▼
用户背景 + 项目素材 + 模板 + JD
        │
        ▼
匹配分析 + 生成前澄清
        │
        ▼
简历生成（事实清洗 + 待确认细节）
        │
        ▼
PDF / DOCX / Markdown / JSON 导出
```

---

## 架构

```text
career_copilot/
├── config.py            统一配置
├── intent.py            关键词解读与确认
├── sources.py           搜索 provider 适配
├── trusted_sites.py     来源白名单、分级、链接校验
├── storage.py           SQLite 去重、投递状态、候选人隔离
├── jd.py                JD 抓取与结构化
├── jd_import.py         手动粘贴 JD 的导入与兜底解析
├── match_score.py       技能/城市/薪资/学历匹配与结论
├── fit_gate.py          生成前适配门禁（不建议投则默认拒绝）
├── evidence.py          claim 级证据台账（待核对项）
├── live_benchmark.py    真实模型生成结果汇总
├── project.py           项目地址抓取与客观画像
├── template.py          简历模板解析
├── resume.py            简历生成、清洗、长度与亮点控制
├── style_profiles.py    8 类岗位样式路由
├── company_brand.py     公司 Logo、品牌色、标签配色
├── exporters.py         Markdown / JSON / DOCX / PDF 渲染
├── service.py           搜索、准备、生成、导出的业务编排
├── graph.py             LangGraph 自动流水线
└── prompts.py           集中管理的提示词

web/                     FastAPI + 单页前端
tests/                   离线测试
```

### 技术栈

- Python 3.11+
- FastAPI + Uvicorn
- LangGraph / LangChain
- Pydantic Settings
- SQLite（WAL）
- ReportLab / python-docx / pdfplumber / openpyxl
- pytest / ruff

---

## API 概览

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/search` | 按确认关键词搜索岗位 |
| `POST` | `/prepare` | 生成前准备：经历候选、项目素材 |
| `POST` | `/resume` | 为选中岗位生成简历 |
| `GET` | `/jobs/feedback` | 当前候选人的投递记录 |
| `POST` | `/jobs/feedback` | 标记已投递 / 不感兴趣 / 已准备 |
| `POST` | `/jd/import` | 粘贴 JD 正文，结构化并保存 |
| `GET` | `/jd/imported` | 查看已导入 JD |
| `DELETE` | `/jd/imported/{id}` | 删除已导入 JD |
| `POST` | `/templates` | 上传并解析简历模板 |
| `GET` | `/company-logos/{file}` | 本地企业 Logo 资产 |
| `GET` | `/sessions/{id}/files/{name}` | 下载会话产物 |

示例：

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

## 安全与隐私

- `.env`、`.env.*`、`*.pem`、`*.key` 已加入 `.gitignore`；
- 数据库、导出目录、上传模板、临时文件不进 Git；
- 下载走会话白名单，不接受任意路径；
- 远程项目抓取有域名白名单，降低 SSRF 风险；
- 投递记录按候选人 key 隔离；
- 默认为本地单用户运行，不包含账号体系与多租户鉴权。

清空浏览器里保存的测试资料：

- 个人档案顶部「清空测试资料」；
- 或直接访问 `http://127.0.0.1:8010/?reset=1`。

这只会清除当前浏览器的姓名、电话、邮箱、个人档案、项目地址和会话 ID，不会删除 `.env` 里的 API 密钥。

如果用于公网部署，请额外增加登录、限流、CSRF、对象存储与数据加密。

---

## 已知边界

- 搜索质量依赖上游 provider；不同关键词、地区、时间范围的结果会有波动；
- `demo` 模式只用于流程验证，链接与岗位均为演示数据；
- 8 类样式目前完整落地的是字号、行距、标题、配色、Logo 标题条、链接与下划线；体制内表格/证件照、严格一页裁切、学术跨页控制仍需要专用模板渲染器；
- 简历中的数字与客观事实仍以用户提供素材为准，AI 补写的实现细节应人工核对后投递。

---

## 最后

这个项目更接近一个**求职流程工程**，而不是一次性的 Prompt Demo：

- 搜索有出处；
- 事实有边界；
- 内容有取舍；
- 版式有规则；
- 生成有测试；
- 导出可投递。

如果它对你的求职或简历工具开发有帮助，欢迎 Star / Issue。
