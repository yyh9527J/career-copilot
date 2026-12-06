# 部署与安全

Career Copilot 默认按**本地单用户**设计：SQLite、本地导出目录、无账号体系。部署到公网前，至少完成下面的隔离与鉴权配置。

## 1. Docker

```bash
docker build -t career-copilot .
docker run --rm -p 8000:8000 \
  -v career-data:/data \
  -e DEEPSEEK_API_KEY=sk-... \
  -e SEARCH_PROVIDER=bocha \
  -e BOCHA_API_KEY=... \
  -e APP_API_TOKEN=change-me \
  career-copilot
```

打开 `http://127.0.0.1:8000`。容器内数据统一放在 `/data`：

| 路径 | 内容 |
|---|---|
| `/data/data/results.db` | SQLite（搜索结果、投递反馈、导入 JD） |
| `/data/exports` | 岗位报告与简历产物 |
| `/data/uploads` | 用户上传的模板 |

不要用 `docker run` 覆盖 `SEARCH_WORKSPACE_ROOT`，否则数据会落到容器临时层。

## 2. 一键公网演示（Render / Hugging Face Spaces）

仓库根目录提供 `render.yaml`。在 Render 里新建 Blueprint、连接本仓库，会得到一个 Docker Web Service，并自动注入：

```text
DEMO_MODE=1
SEARCH_WORKSPACE_ROOT=/data
```

`DEMO_MODE=1` 不需要任何 LLM / 搜索 API Key，岗位和候选人都是固定虚构数据，适合放在公网给人点。**不要把 `DEEPSEEK_API_KEY` 配到公开 Demo 上**，否则任何人都能消耗你的额度。

免费实例没有持久磁盘，SQLite 和导出文件会随重启清空；Demo 不依赖持久化，刷新页面重新生成即可。若需要留存，请升级到带磁盘的实例并挂载 `/data`。

Hugging Face Spaces 使用 Docker SDK：新建 Space → 上传本仓库 → 在 Space 的 README 顶部加：

```yaml
---
title: Career Copilot Demo
sdk: docker
app_port: 8000
---
```

并在 Space 的 Settings 里设置 `DEMO_MODE=1`。Space 会把容器端口 8000 暴露为公网地址。

> 我本地没有 Docker、Render/HF 账号和上传凭证，因此这一步只完成了可部署配置；公网 URL 需要账号侧点击创建。

## 3. 反向代理

建议由 Nginx/Caddy 终止 TLS，只把应用暴露到内网：

```nginx
server {
    listen 443 ssl;
    server_name career.example.com;

    client_max_body_size 20m;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

## 4. 写接口鉴权

设置 `APP_API_TOKEN` 后，所有 `POST/PUT/PATCH/DELETE` 请求必须带：

```http
X-API-Token: change-me
```

未设置时保持本地零配置。注意：这不是多租户账号体系，所有会话仍共享同一个数据目录；公网部署应在外层再加登录代理（如 Authelia、Cloudflare Access），或在代码中接入真正的用户系统。

`DEMO_MODE=1` 时还有一层保护：即使没有设置 `APP_API_TOKEN`，`POST /settings`、`DELETE /sessions|templates|jd/imported`、`GET /metrics`、`GET /analytics/funnel` 也会返回 403；需要开放时设置 token 并在请求头带 `X-API-Token`。导入 JD、上传模板和项目分析仍作为演示功能保留。

## 5. 资源与限制

- 单次会话产物默认 1 小时后清理，`SESSION_TTL_SECONDS` 可调；
- 反向代理层应限制请求体大小（示例为 20 MB），应用本身不再重复设限；
- LLM 与搜索 API 的 key 只放在环境变量，不写入数据库；
- JD 导入正文会保存在 SQLite，含公司/岗位信息，不保存招聘者个人联系方式；
- 备份 `/data` 时注意：其中可能含用户简历与联系方式，属于敏感数据。

## 6. 健康检查

```bash
curl http://127.0.0.1:8000/health
```

返回服务状态、模型 provider、搜索 provider 和活跃会话数，不返回密钥。
