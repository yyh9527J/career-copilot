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

## 2. 反向代理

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

## 3. 写接口鉴权

设置 `APP_API_TOKEN` 后，所有 `POST/PUT/PATCH/DELETE` 请求必须带：

```http
X-API-Token: change-me
```

未设置时保持本地零配置。注意：这不是多租户账号体系，所有会话仍共享同一个数据目录；公网部署应在外层再加登录代理（如 Authelia、Cloudflare Access），或在代码中接入真正的用户系统。

## 4. 资源与限制

- 单次会话产物默认 1 小时后清理，`SESSION_TTL_SECONDS` 可调；
- 反向代理层应限制请求体大小（示例为 20 MB），应用本身不再重复设限；
- LLM 与搜索 API 的 key 只放在环境变量，不写入数据库；
- JD 导入正文会保存在 SQLite，含公司/岗位信息，不保存招聘者个人联系方式；
- 备份 `/data` 时注意：其中可能含用户简历与联系方式，属于敏感数据。

## 5. 健康检查

```bash
curl http://127.0.0.1:8000/health
```

返回服务状态、模型 provider、搜索 provider 和活跃会话数，不返回密钥。
