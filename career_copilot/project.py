"""项目地址解读：Git 仓库 / 本地目录 / 在线 Demo → 结构化项目画像。

支持四种输入：
1. GitHub 仓库链接   https://github.com/owner/repo
2. Gitee 仓库链接    https://gitee.com/owner/repo
3. 本地项目文件夹    E:\\my-project（必须在允许的目录内）
4. 在线 Demo 网址    https://example.com/demo

安全约束：
- Git 仓库限定域名白名单；公网 Demo 校验 DNS/IP 与每次重定向，阻止 SSRF；
- 本地目录必须在 allowed_roots 内，阻止读取任意磁盘文件；
- 抓取内容有数量与大小上限，不 clone 整个仓库。

防幻觉约束：
- 画像只描述"项目客观事实"（技术栈、功能、结构），有证据来源；
- "个人贡献"字段留空并标记 needs_user_input，绝不从代码推断作者。
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from career_copilot.config import Settings
from career_copilot.documents import decode_text
from career_copilot.intent import parse_json_object
from career_copilot.prompts import CODE_POINTS_PROMPT, PROJECT_PROMPT
from career_copilot.utils import clean_text, now_text

USER_AGENT = "Mozilla/5.0 (compatible; CareerCopilot/1.0; project reader)"

# 远程地址白名单：防止把内网地址传进来做 SSRF
ALLOWED_HOSTS = {
    "github.com", "www.github.com", "api.github.com", "raw.githubusercontent.com",
    "gitee.com", "www.gitee.com",
}
GITHUB_API = "https://api.github.com"
GITEE_API = "https://gitee.com/api/v5"

# 关键文件：用于识别技术栈与项目功能
MANIFEST_FILES = {
    "package.json", "requirements.txt", "pyproject.toml", "setup.py", "pom.xml",
    "build.gradle", "go.mod", "Cargo.toml", "Gemfile", "composer.json", "Dockerfile",
    "docker-compose.yml", "Makefile", "README.md", "readme.md", "README.rst",
}
SOURCE_SUFFIXES = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".cpp", ".c", ".vue", ".php"}

# 源码采样优先级：核心代码目录靠前；测试/文档/示例/依赖靠后，避免浪费采样额度
_PRIORITY_DIRS = ("src/", "lib/", "app/", "internal/", "cmd/", "server/", "core/", "api/")
_EXCLUDE_DIRS = ("test/", "tests/", "__tests__", "docs/", "doc/", "example/",
                 "examples/", "vendor/", "demo/", "mock/", "fixture/", "spec/",
                 "node_modules/", "dist/", "build/")


def _source_priority(relative: str) -> tuple[int, str]:
    """返回排序键：分值越高越先采样（返回负值使升序排列时高分在前）。"""
    rel = relative.replace("\\", "/")
    score = 0
    for prefix in _PRIORITY_DIRS:
        if rel.startswith(prefix) or f"/{prefix}" in rel:
            score += 10
            break
    for seg in _EXCLUDE_DIRS:
        if seg in rel:
            score -= 20
    return (-score, rel)


def _source_limits(settings: Settings | None) -> tuple[int, int]:
    """从配置取 (源码文件上限, 单文件截断字符数)，带兜底默认值。"""
    settings = settings or Settings()
    max_sources = max(1, int(getattr(settings, "project_max_source_files", 25)))
    source_chars = max(200, int(getattr(settings, "project_max_source_chars", 2000)))
    return max_sources, source_chars


@dataclass
class ProjectSnapshot:
    """抓取到的原始素材：所有内容都带来源，便于画像引用依据。"""
    kind: str = ""          # github / gitee / local / demo
    name: str = ""
    url: str = ""
    description: str = ""
    language: str = ""
    topics: list[str] = field(default_factory=list)
    readme: str = ""
    tree: list[str] = field(default_factory=list)
    manifests: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    demo_text: str = ""
    stars: int = 0
    forks: int = 0
    updated_at: str = ""
    fetched_at: str = ""

    def to_context(self, max_chars: int = 16000, source_chars: int = 2000) -> str:
        """转成给模型看的素材文本，按重要性截断。"""
        parts = [
            f"项目来源：{self.kind}",
            f"名称：{self.name}",
            f"地址：{self.url}",
        ]
        if self.description:
            parts.append(f"仓库描述：{self.description}")
        if self.language:
            parts.append(f"主语言：{self.language}")
        if self.topics:
            parts.append(f"标签：{', '.join(self.topics)}")
        if self.stars or self.forks:
            parts.append(f"Stars：{self.stars}，Forks：{self.forks}")
        if self.tree:
            parts.append("目录结构（前 80 项）：\n" + "\n".join(self.tree[:80]))
        if self.readme:
            parts.append("README（节选）：\n" + self.readme[:4000])
        if self.manifests:
            blocks = []
            for name, content in self.manifests.items():
                blocks.append(f"[{name}]\n{content[:1200]}")
            parts.append("依赖与配置文件：\n" + "\n".join(blocks))
        if self.sources:
            blocks = []
            for name, content in self.sources.items():
                blocks.append(f"[{name}]\n{content[:source_chars]}")
            parts.append("源码节选：\n" + "\n".join(blocks))
        if self.demo_text:
            parts.append("在线页面文本（节选）：\n" + self.demo_text[:3000])
        text = "\n\n".join(parts)
        return text[:max_chars]


def classify_source(value: str) -> str:
    """判断输入是哪种项目地址。"""
    value = (value or "").strip()
    if not value:
        return "unknown"
    if value.startswith(("http://", "https://")):
        parsed = urllib.parse.urlparse(value)
        host = (parsed.hostname or "").lower()
        if host in {"github.com", "www.github.com"}:
            return "github"
        if host in {"gitee.com", "www.gitee.com"}:
            return "gitee"
        return "demo"
    # Windows 盘符路径或绝对路径
    if re.match(r"^[A-Za-z]:[\\/]", value) or value.startswith(("/", "\\")):
        return "local"
    return "unknown"


def parse_repo_url(value: str) -> tuple[str, str]:
    """从仓库 URL 提取 (owner, repo)，失败抛 ValueError。"""
    parsed = urllib.parse.urlparse(value.strip())
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        raise ValueError(f"无法从地址解析仓库：{value}")
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo:
        raise ValueError(f"仓库地址缺少 owner 或 repo：{value}")
    return owner, repo


def _check_host(url: str, allow_demo: bool = False) -> None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
        raise ValueError("项目地址仅支持不带账号信息的 http(s) URL")
    if not allow_demo and host not in ALLOWED_HOSTS:
        raise ValueError(f"不允许访问域名 {host}：仓库接口仅支持 GitHub、Gitee")
    if not allow_demo:
        return
    try:
        addresses = socket.getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ValueError(f"无法解析 Demo 域名：{host}") from exc
    if not addresses:
        raise ValueError(f"Demo 域名没有可用 IP：{host}")
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise ValueError(f"为防止 SSRF，禁止访问非公网地址：{ip}")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_demo: bool):
        self.allow_demo = allow_demo

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_host(newurl, allow_demo=self.allow_demo)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get(url: str, token: str = "", accept: str = "application/vnd.github+json",
              allow_demo: bool = False) -> str:
    _check_host(url, allow_demo=allow_demo)
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(_SafeRedirectHandler(allow_demo))
    try:
        with opener.open(request, timeout=20) as response:
            _check_host(response.geturl(), allow_demo=allow_demo)
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("项目页面或文件超过 2MB 安全上限")
            return raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise ValueError(f"请求失败（HTTP {exc.code}）：{url}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"无法连接：{exc.reason}") from exc


def _safe_path(root: Path, relative: str) -> Path | None:
    """确保 relative 在 root 内，且不是路径穿越。"""
    candidate = (root / relative).resolve()
    root_real = root.resolve()
    if candidate == root_real or root_real in candidate.parents:
        return candidate
    return None


def _allowed_local(path: Path, settings: Settings | None = None) -> bool:
    """本地路径必须落在 Settings.allowed_local_roots() 内。"""
    settings = settings or Settings()
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root_path in settings.allowed_local_roots():
        try:
            if resolved == root_path or root_path in resolved.parents:
                return True
        except OSError:
            continue
    return False


def _collect_local(root: Path, snapshot: ProjectSnapshot, max_files: int = 40,
                   settings: Settings | None = None) -> None:
    """遍历本地目录，收集清单文件与源码节选；源码按优先级采样。"""
    snapshot.name = root.name
    snapshot.url = str(root)
    snapshot.kind = "local"
    files = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
               for part in path.parts):
            continue
        try:
            relative = str(path.relative_to(root)).replace("\\", "/")
        except ValueError:
            continue
        files.append(relative)
        if len(files) >= max(1, max_files):
            break
    snapshot.tree = sorted(files)

    # 第一遍：读 manifest（README / 依赖清单）
    for relative in files:
        name = Path(relative).name
        if name.lower() not in MANIFEST_FILES:
            continue
        path = _safe_path(root, relative)
        if path is None or not path.is_file():
            continue
        try:
            if path.stat().st_size > 200_000:
                continue
            text, _encoding = decode_text(path.read_bytes())
        except OSError:
            continue
        if name.lower().startswith("readme"):
            snapshot.readme = text[:5000]
        else:
            snapshot.manifests[relative] = text
        if len(snapshot.manifests) >= 12:
            break

    # 第二遍：按优先级选核心源码，控制采样额度
    max_sources, source_chars = _source_limits(settings)
    source_candidates = [
        rel for rel in files
        if Path(rel).suffix.lower() in SOURCE_SUFFIXES
        and Path(rel).name.lower() not in MANIFEST_FILES
    ]
    source_candidates.sort(key=_source_priority)
    for relative in source_candidates[:max_sources]:
        path = _safe_path(root, relative)
        if path is None or not path.is_file():
            continue
        try:
            if path.stat().st_size > 200_000:
                continue
            text, _encoding = decode_text(path.read_bytes())
        except OSError:
            continue
        snapshot.sources[relative] = text[:source_chars]


def _fetch_github(owner: str, repo: str, snapshot: ProjectSnapshot, token: str = "",
                  settings: Settings | None = None) -> None:
    base = f"{GITHUB_API}/repos/{owner}/{repo}"
    meta = json.loads(_http_get(base, token))
    snapshot.name = meta.get("name") or repo
    snapshot.description = meta.get("description") or ""
    snapshot.language = meta.get("language") or ""
    snapshot.topics = meta.get("topics") or []
    snapshot.stars = int(meta.get("stargazers_count") or 0)
    snapshot.forks = int(meta.get("forks_count") or 0)
    snapshot.updated_at = meta.get("updated_at") or ""
    snapshot.kind = "github"
    snapshot.url = meta.get("html_url") or f"https://github.com/{owner}/{repo}"

    branch = meta.get("default_branch") or "main"
    tree_data = json.loads(_http_get(f"{base}/git/trees/{branch}?recursive=1", token))
    snapshot.tree = [item["path"] for item in tree_data.get("tree", [])[:200] if item.get("path")]

    # 先读 manifest（README / 依赖清单）
    for relative in snapshot.tree:
        name = Path(relative).name
        if name.lower() not in MANIFEST_FILES:
            continue
        try:
            content = _http_get(
                f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{relative}",
                token, accept="text/plain",
            )
        except ValueError:
            continue
        if name.lower().startswith("readme"):
            snapshot.readme = content[:5000]
        else:
            snapshot.manifests[relative] = content[:2000]

    # 按优先级选源码，控制 raw 请求数避免过慢
    max_sources, source_chars = _source_limits(settings)
    max_sources = min(max_sources, 20)  # GitHub raw 请求数硬上限
    source_candidates = [
        rel for rel in snapshot.tree
        if Path(rel).suffix.lower() in SOURCE_SUFFIXES
        and Path(rel).name.lower() not in MANIFEST_FILES
    ]
    source_candidates.sort(key=_source_priority)
    for relative in source_candidates[:max_sources]:
        try:
            content = _http_get(
                f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{relative}",
                token, accept="text/plain",
            )
        except ValueError:
            continue
        snapshot.sources[relative] = content[:source_chars]


def _fetch_gitee(owner: str, repo: str, snapshot: ProjectSnapshot, token: str = "") -> None:
    base = f"{GITEE_API}/repos/{owner}/{repo}"
    meta = json.loads(_http_get(base, token, accept="application/json"))
    snapshot.name = meta.get("name") or repo
    snapshot.description = meta.get("description") or ""
    snapshot.language = meta.get("language") or ""
    snapshot.stars = int(meta.get("stargazers_count") or 0)
    snapshot.forks = int(meta.get("forks_count") or 0)
    snapshot.kind = "gitee"
    snapshot.url = meta.get("html_url") or f"https://gitee.com/{owner}/{repo}"

    branch = meta.get("default_branch") or "master"
    tree_data = json.loads(_http_get(
        f"{base}/git/trees/{branch}?recursive=1", token, accept="application/json"
    ))
    snapshot.tree = [item["path"] for item in tree_data.get("tree", [])[:200] if item.get("path")]

    for relative in snapshot.tree:
        name = Path(relative).name
        if name.lower() in MANIFEST_FILES:
            encoded = urllib.parse.quote(relative, safe="/")
            try:
                content = _http_get(
                    f"https://gitee.com/{owner}/{repo}/raw/{branch}/{encoded}",
                    token, accept="text/plain",
                )
            except ValueError:
                continue
            if name.lower().startswith("readme"):
                snapshot.readme = content[:5000]
            else:
                snapshot.manifests[relative] = content[:2000]


def _fetch_demo(url: str, snapshot: ProjectSnapshot) -> None:
    snapshot.kind = "demo"
    snapshot.url = url
    snapshot.name = urllib.parse.urlparse(url).netloc
    raw = _http_get(url, accept="text/html", allow_demo=True)
    snapshot.demo_text = clean_text(raw)[:6000]


def fetch_project(value: str, settings: Settings | None = None) -> ProjectSnapshot:
    """按地址类型抓取项目素材；失败抛 ValueError。"""
    settings = settings or Settings()
    kind = classify_source(value)
    snapshot = ProjectSnapshot(url=value, fetched_at=now_text())
    token = getattr(settings, "github_token", "") or ""

    if kind == "local":
        root = Path(value.strip().strip('"').strip("'"))
        if not root.is_dir():
            raise ValueError(f"本地目录不存在：{root}")
        if not _allowed_local(root, settings):
            allowed = ", ".join(str(p) for p in settings.allowed_local_roots()) or "(无)"
            raise ValueError(
                f"本地目录不在允许范围内：{root}。"
                f"请将路径放在白名单内，或在 .env 设置 ALLOWED_PROJECT_ROOTS。"
                f"当前允许：{allowed}"
            )
        _collect_local(root, snapshot, max_files=getattr(settings, "max_project_files", 200),
                       settings=settings)
    elif kind in {"github", "gitee"}:
        owner, repo = parse_repo_url(value)
        if kind == "github":
            _fetch_github(owner, repo, snapshot, token, settings)
        else:
            _fetch_gitee(owner, repo, snapshot,
                         getattr(settings, "gitee_token", "") or token)
    elif kind == "demo":
        _fetch_demo(value, snapshot)
    else:
        raise ValueError(f"无法识别项目地址：{value}")

    return snapshot


def _normalize_code_points(points, settings: Settings | None = None) -> list[dict]:
    """归一化代码工作点：过滤空 summary、files 转列表、截断条数。"""
    if not isinstance(points, list):
        return []
    settings = settings or Settings()
    limit = max(1, int(getattr(settings, "project_code_points_max", 12)))
    out: list[dict] = []
    for p in points:
        if not isinstance(p, dict):
            continue
        summary = str(p.get("summary") or "").strip()
        if not summary:
            continue
        files = p.get("files") or []
        if isinstance(files, str):
            files = [files]
        files = [str(f).strip() for f in files if str(f).strip()][:6]
        out.append({
            "summary": summary[:80],
            "files": files,
            "kind": str(p.get("kind") or "other").strip()[:20] or "other",
            "detail": str(p.get("detail") or "").strip()[:200],
            "evidence": str(p.get("evidence") or "").strip()[:200],
        })
        if len(out) >= limit:
            break
    return out


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_GENERIC_READABLE_NAMES = {"readme", "demo", "demo app", "文档", "说明", "项目说明", "项目介绍"}


def _readable_name(name: str, snapshot: ProjectSnapshot) -> str:
    """项目名优先用中文可读名，避免简历里出现 demo_project 这类英文目录名。"""
    current = str(name or "").strip()
    if current and _CJK_RE.search(current):
        return current
    for line in (snapshot.readme or "").splitlines():
        text = line.strip().lstrip("#").strip()
        if not text or len(text) > 40 or text.lower() in _GENERIC_READABLE_NAMES:
            continue
        if _CJK_RE.search(text):
            return text
    description = str(snapshot.description or "").strip()
    if description and _CJK_RE.search(description):
        return description[:30]
    return current


def analyze_project(snapshot: ProjectSnapshot, llm=None, settings: Settings | None = None) -> dict:
    """用 LLM 把素材转成结构化项目画像 + 代码工作点；无 LLM 时返回规则兜底画像。"""
    settings = settings or Settings()
    context = snapshot.to_context()
    profile: dict | None = None
    if llm is not None:
        try:
            from langchain_core.messages import HumanMessage

            response = llm.invoke([HumanMessage(content=PROJECT_PROMPT.format(context=context))])
            parsed = parse_json_object(response)
            if parsed:
                profile = normalize_profile(parsed, snapshot)
        except Exception:  # noqa: BLE001 - 解析失败降级
            pass
    if profile is None:
        profile = fallback_profile(snapshot)

    # 深读：独立调用提取代码工作点，失败不影响画像
    code_points: list[dict] = []
    if llm is not None and getattr(settings, "project_deep_read", True):
        try:
            from langchain_core.messages import HumanMessage

            max_points = max(1, int(getattr(settings, "project_code_points_max", 12)))
            response = llm.invoke([HumanMessage(
                content=CODE_POINTS_PROMPT.format(context=context, max=max_points),
            )])
            parsed = parse_json_object(response)
            if isinstance(parsed, dict):
                code_points = parsed.get("code_points") or []
        except Exception:  # noqa: BLE001 - 深读失败降级为空
            pass
    profile["code_points"] = _normalize_code_points(code_points, settings)
    profile["name"] = _readable_name(profile.get("name"), snapshot)
    return profile


def normalize_profile(data: dict, snapshot: ProjectSnapshot) -> dict:
    """归一化画像字段，保证类型与长度。"""
    def as_list(value, limit: int) -> list[str]:
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()][:limit]

    return {
        "name": str(data.get("name") or snapshot.name).strip(),
        "one_liner": str(data.get("one_liner") or "").strip()[:200],
        "tech_stack": as_list(data.get("tech_stack"), 15),
        "features": as_list(data.get("features"), 10),
        "architecture": str(data.get("architecture") or "").strip()[:400],
        "evidence": as_list(data.get("evidence"), 8),
        "metrics": as_list(data.get("metrics"), 6),
        "code_points": _normalize_code_points(data.get("code_points")),
        "contribution": "",  # 必须由用户提供，不从代码推断
        "needs_user_input": True,
        "source_kind": snapshot.kind,
        "source_url": snapshot.url,
        "repo_stars": snapshot.stars,
        "repo_forks": snapshot.forks,
        "fetched_at": snapshot.fetched_at,
    }


def fallback_profile(snapshot: ProjectSnapshot) -> dict:
    """无 LLM 时的规则兜底：技术栈从依赖文件推断，功能从 README 首段提取。"""
    tech: list[str] = []
    for name, content in snapshot.manifests.items():
        lowered = content.lower()
        for keyword in ("react", "vue", "angular", "next.js", "spring", "django", "flask",
                        "fastapi", "langchain", "pytorch", "tensorflow", "mysql", "redis",
                        "postgresql", "mongodb", "docker", "kubernetes"):
            if keyword in lowered and keyword.title() not in tech:
                tech.append(keyword.title())
        if "package.json" in name:
            try:
                pkg = json.loads(content)
                for dep in list((pkg.get("dependencies") or {}).keys())[:6]:
                    if dep not in tech:
                        tech.append(dep)
            except ValueError:
                pass
    if snapshot.language and snapshot.language not in tech:
        tech.append(snapshot.language)

    features = []
    for line in snapshot.readme.splitlines():
        line = line.strip(" #-*•\t")
        if 8 <= len(line) <= 120:
            features.append(line)
        if len(features) >= 5:
            break

    return normalize_profile({
        "name": snapshot.name,
        "one_liner": snapshot.description or (features[0] if features else ""),
        "tech_stack": tech,
        "features": features,
        "architecture": "",
        "evidence": list(snapshot.manifests.keys())[:6],
        "metrics": [],
    }, snapshot)


def project_profile_to_text(profile: dict, confirmed: bool = False) -> str:
    """把项目画像转成简历素材文本。

    confirmed=True 表示用户已在内容确认弹窗中确认「全部由本人完成」，
    此时不能再提示「待你补充个人贡献」，否则模型会继续回避写项目职责。
    """
    lines = [f"项目：{profile.get('name', '')}"]
    source_url = str(profile.get("source_url") or "").strip()
    if source_url.startswith(("http://", "https://")):
        lines.append("项目地址：" + source_url)
    if profile.get("one_liner"):
        lines.append(f"简介：{profile['one_liner']}")
    if profile.get("tech_stack"):
        lines.append("技术栈：" + "、".join(profile["tech_stack"]))
    if profile.get("features"):
        lines.append("已实现功能：" + "；".join(profile["features"]))
    if profile.get("architecture"):
        lines.append(f"架构：{profile['architecture']}")
    if profile.get("metrics"):
        lines.append("可核验数据：" + "；".join(profile["metrics"]))
    code_points = profile.get("code_points") or []
    if code_points:
        lines.append("代码工作点（从源码提取）：")
        for cp in code_points:
            files = "、".join(cp.get("files") or []) or "（未标注文件）"
            kind = cp.get("kind") or ""
            line = f"- [{kind}] {cp.get('summary', '')}"
            detail = str(cp.get("detail") or "").strip()
            if detail:
                line += f"；细节：{detail}"
            line += f"（依据：{files}）"
            lines.append(line)
    if confirmed:
        lines.append("【已确认】用户已确认上述代码工作点均为本人完成，可直接作为简历职责与成果素材。")
    else:
        lines.append("【待你补充】该项目你本人负责的模块与具体贡献（AI 不从代码推断作者）")
    return "\n".join(lines)


__all__ = [
    "ProjectSnapshot", "ALLOWED_HOSTS", "analyze_project", "classify_source",
    "fetch_project", "fallback_profile", "normalize_profile", "parse_repo_url",
    "project_profile_to_text",
]
