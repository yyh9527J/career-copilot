"""统一配置：合并 job-market-agent 的搜索配置与 domain-agent 的文档配置。

所有路径都以项目根目录为基准，并阻止越界写入。测试可通过
``AGENT_ENV_FILE`` 指向独立的环境文件，或在构造 Settings 时显式传参。
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

LLM_PROVIDERS = {
    "deepseek": {"label": "DeepSeek", "default_model": "deepseek-chat"},
    "openai": {"label": "OpenAI", "default_model": "gpt-4o-mini"},
    "qwen": {"label": "通义千问", "default_model": "qwen-plus"},
    "zhipu": {"label": "智谱 AI", "default_model": "glm-4-flash"},
    "custom": {"label": "自定义（OpenAI 兼容）", "default_model": ""},
}
SEARCH_PROVIDERS = {
    "auto": {"label": "自动选择", "key_field": ""},
    "bocha": {"label": "博查", "key_field": "bocha_api_key"},
    "tavily": {"label": "Tavily", "key_field": "tavily_api_key"},
    "serper": {"label": "Serper", "key_field": "serper_api_key"},
    "demo": {"label": "离线演示", "key_field": ""},
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", env_file_encoding="utf-8")

    # ---------- 大模型（OpenAI 兼容端点，可在 Web 设置中切换） ----------
    llm_provider: str = "deepseek"
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    qwen_api_key: str = ""
    qwen_model: str = "qwen-plus"
    qwen_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    zhipu_api_key: str = ""
    zhipu_model: str = "glm-4-flash"
    zhipu_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    custom_api_key: str = ""
    custom_model: str = ""
    custom_base_url: str = ""
    # 所有模型共用的生成温度；保留原环境变量名以兼容已有 .env。
    deepseek_temperature: float = 0.3

    # ---------- 搜索 ----------
    search_workspace_root: str = ""
    search_db_path: str = "data/results.db"
    search_source: str = "auto"  # 旧配置；SEARCH_PROVIDER 非空时优先
    demo_mode: bool = False     # 零 Key 公开演示：固定数据、不访问模型和真实搜索
    search_provider: str = ""   # auto / bocha / tavily / serper / demo
    search_timeout: int = 20
    bocha_api_key: str = ""
    tavily_api_key: str = ""
    serper_api_key: str = ""
    search_default_limit: int = 10
    search_max_limit: int = 30
    search_query_variants: int = 4         # 主查询 + 同义岗位查询组，提升召回
    # ---------- 正规招聘站点偏好 ----------
    trusted_site_search: bool = True       # 追加站点定向查询，优先召回正规招聘站
    trusted_site_query_count: int = 2      # 额外定向查询数量（0 表示只用主查询）
    trusted_site_require_link: bool = True  # 结果必须有合法 http(s) 链接才保留

    # ---------- 文档解析（来自 domain-agent） ----------
    max_file_chars: int = 4000
    max_analyze_chars: int = 16000
    max_jd_chars: int = 12000

    # ---------- 项目与模板 ----------
    github_token: str = ""
    gitee_token: str = ""
    # 本地项目目录白名单，逗号分隔；始终额外允许项目根目录。
    # 为空时：非 Windows 仅项目根；Windows 额外兼容 D:\ E:\ F:\
    allowed_project_roots: str = ""
    max_project_files: int = 200
    template_max_chars: int = 10000
    # ---------- 深度代码挖掘与经历脚手架 ----------
    project_deep_read: bool = True        # 启用深读 + 代码工作点分析
    project_experience_scaffold: bool = True  # 启用实习职责模板候选
    project_max_source_files: int = 40   # 单个项目采样的源码文件上限
    project_max_source_chars: int = 3000  # 单个源码文件截断字符数
    project_code_points_max: int = 20    # 代码工作点输出条数上限

    # ---------- 简历与 JD ----------
    resume_output_dir: str = "exports/resumes"
    jd_cache_dir: str = "data/jds"
    top_jobs_for_resume: int = 3
    top_jd_sections: int = 6

    # ---------- 运行 ----------
    agent_recursion_limit: int = 25
    app_host: str = "127.0.0.1"
    app_port: int = 8010
    # 可选 API Token：非空时，写接口要求 X-API-Token；默认关闭，适配本地单机
    app_api_token: str = ""
    # 生产环境可切换为真实 embedding；不配置时使用离线 hash baseline。
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_base_url: str = ""
    # 会话空闲超时（秒）：超时后从内存移除并删除 exports/sessions/<id>
    session_ttl_seconds: int = 3600

    @property
    def active_search_provider(self) -> str:
        if self.demo_mode:
            return "demo"
        return (self.search_provider or self.search_source or "auto").strip().lower()

    def llm_connection(self, provider: str | None = None) -> dict:
        """返回指定模型服务的连接信息；密钥仅供服务端构造客户端使用。"""
        selected = (provider or self.llm_provider or "deepseek").strip().lower()
        if selected not in LLM_PROVIDERS:
            raise ValueError(f"不支持的大模型服务：{selected}")
        preset = LLM_PROVIDERS[selected]
        return {
            "provider": selected,
            "label": preset["label"],
            "api_key": str(getattr(self, f"{selected}_api_key") or "").strip(),
            "model": str(
                getattr(self, f"{selected}_model") or preset["default_model"]
            ).strip(),
            "base_url": str(getattr(self, f"{selected}_base_url") or "").strip(),
            "temperature": self.deepseek_temperature,
        }

    @property
    def root_path(self) -> Path:
        """项目根目录：一律返回绝对路径，避免与 output_path 的绝对路径做 relative_to 时报错。"""
        raw = Path(self.search_workspace_root) if self.search_workspace_root else PROJECT_ROOT
        return raw if raw.is_absolute() else Path(os.path.realpath(raw))

    @property
    def db_path(self) -> Path:
        path = Path(self.search_db_path)
        return path if path.is_absolute() else self.root_path / path

    @property
    def jd_dir(self) -> Path:
        path = Path(self.jd_cache_dir)
        return path if path.is_absolute() else self.root_path / path

    @property
    def resume_dir(self) -> Path:
        path = Path(self.resume_output_dir)
        return path if path.is_absolute() else self.root_path / path

    def output_path(self, value: str) -> Path:
        """把路径解析为项目内的绝对文件路径，并自动创建父目录。"""
        if not value.strip():
            raise ValueError("输出路径不能为空")
        path = Path(value)
        candidate = path if path.is_absolute() else self.root_path / path
        real_path = Path(os.path.realpath(candidate))
        root = Path(os.path.realpath(self.root_path))
        if real_path != root and root not in real_path.parents:
            raise ValueError(f"只能写入项目目录 {root} 内的文件")
        real_path.parent.mkdir(parents=True, exist_ok=True)
        return real_path

    def allowed_local_roots(self) -> list[Path]:
        """本地项目可读根目录列表（已 resolve）。

        规则：
        1. 始终包含项目根目录；
        2. ``allowed_project_roots`` 中逗号分隔的路径全部加入；
        3. 若未配置且当前为 Windows，额外兼容 D:\\ / E:\\ / F:\\（历史行为）。
        """
        roots: list[Path] = []
        seen: set[str] = set()

        def _add(raw: str | Path) -> None:
            try:
                resolved = Path(raw).expanduser().resolve()
            except OSError:
                return
            key = str(resolved).lower()
            if key in seen:
                return
            seen.add(key)
            roots.append(resolved)

        _add(self.root_path)
        for part in (self.allowed_project_roots or "").split(","):
            part = part.strip().strip('"').strip("'")
            if part:
                _add(part)
        if not (self.allowed_project_roots or "").strip() and os.name == "nt":
            for drive in ("D:\\", "E:\\", "F:\\"):
                _add(drive)
        return roots


def load_settings() -> Settings:
    """加载配置：优先使用 AGENT_ENV_FILE，否则用项目根目录的 .env。"""
    env_file = os.getenv("AGENT_ENV_FILE")
    if not env_file:
        default_env = PROJECT_ROOT / ".env"
        env_file = str(default_env) if default_env.exists() else None
    return Settings(_env_file=env_file)


# 允许通过 Web 写入 .env 的键白名单（防止任意键被注入）
ENV_WRITABLE_KEYS = {
    "LLM_PROVIDER",
    "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL", "DEEPSEEK_TEMPERATURE",
    "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL",
    "QWEN_API_KEY", "QWEN_MODEL", "QWEN_BASE_URL",
    "ZHIPU_API_KEY", "ZHIPU_MODEL", "ZHIPU_BASE_URL",
    "CUSTOM_API_KEY", "CUSTOM_MODEL", "CUSTOM_BASE_URL",
    "BOCHA_API_KEY", "TAVILY_API_KEY", "SERPER_API_KEY",
    "SEARCH_SOURCE", "SEARCH_PROVIDER",
    "GITHUB_TOKEN", "GITEE_TOKEN",
    "ALLOWED_PROJECT_ROOTS",
    "SESSION_TTL_SECONDS",
    "APP_HOST", "APP_PORT",
    "PROJECT_DEEP_READ", "PROJECT_EXPERIENCE_SCAFFOLD",
    "PROJECT_MAX_SOURCE_FILES", "PROJECT_MAX_SOURCE_CHARS", "PROJECT_CODE_POINTS_MAX",
}


def key_status(settings: Settings | None = None) -> dict:
    """返回提供商选项与密钥就绪状态，绝不包含明文密钥。"""
    settings = settings or load_settings()
    llm_options = []
    for provider, preset in LLM_PROVIDERS.items():
        connection = settings.llm_connection(provider)
        llm_options.append({
            "id": provider,
            "label": preset["label"],
            "model": connection["model"],
            "base_url": connection["base_url"],
            "api_key_configured": bool(connection["api_key"]),
        })
    search_options = [
        {
            "id": provider,
            "label": preset["label"],
            "api_key_configured": bool(
                getattr(settings, preset["key_field"]) if preset["key_field"] else True
            ),
        }
        for provider, preset in SEARCH_PROVIDERS.items()
    ]
    current = settings.llm_connection()
    return {
        "keys": {
            "deepseek_api_key": bool(settings.deepseek_api_key),
            "bocha_api_key": bool(settings.bocha_api_key),
            "tavily_api_key": bool(settings.tavily_api_key),
            "serper_api_key": bool(settings.serper_api_key),
            "github_token": bool(settings.github_token),
            "gitee_token": bool(settings.gitee_token),
        },
        "llm_provider": current["provider"],
        "llm_providers": llm_options,
        "model": current["model"],
        "base_url": current["base_url"],
        "temperature": current["temperature"],
        "search_provider": settings.active_search_provider,
        "search_source": settings.active_search_provider,
        "search_providers": search_options,
        "trusted_site_search": settings.trusted_site_search,
        "session_ttl_seconds": settings.session_ttl_seconds,
        "allowed_project_roots": [str(p) for p in settings.allowed_local_roots()],
        "app_host": settings.app_host,
        "app_port": settings.app_port,
    }


def update_env_file(updates: dict, settings: Settings | None = None) -> Path:
    """安全合并写入项目根目录的 .env 文件。

    - 只接受 ENV_WRITABLE_KEYS 白名单内的键；
    - 保留已有键的顺序与注释，仅更新或追加；
    - 过滤值中的换行，防止破坏文件结构；
    - 返回写入的 .env 路径。
    """
    settings = settings or load_settings()
    env_path = PROJECT_ROOT / ".env"
    filtered = {
        key: str(value).replace("\n", " ").replace("\r", " ").strip()
        for key, value in updates.items()
        if key in ENV_WRITABLE_KEYS and str(value).strip()
    }
    if not filtered:
        return env_path

    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    existing: dict[str, int] = {}
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        existing[stripped.split("=", 1)[0].strip()] = idx

    for key, value in filtered.items():
        if key in existing:
            lines[existing[key]] = f"{key}={value}"
        else:
            lines.append(f"{key}={value}")

    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return env_path
