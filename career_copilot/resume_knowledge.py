"""简历写作知识库：把长期沉淀的写作细则与优秀范例注入简历生成提示词。

知识库是纯文件资产，放在 ``career_copilot/knowledge/resume/``：
- ``rules.md``：写作细则，规范结构与表达；
- ``packaging.md``：包装细则的人类可读版与回退版本；程序默认读取 ``rules/library.jsonl``；
- ``style.md``：简历样式细则，负责信息层级、留白、密度与视觉节奏；
- ``hr_view.md``：HR 视角细则，负责招聘方筛选逻辑与专业度；
- ``examples/``：优秀范例，支持 .md/.txt 文本与 .png/.jpg 图片（图片走可选 OCR）。

规模控制（范例可以一直加，提示词不会膨胀）：
- 细则全量注入，各 4000 字上限，超出会截断并在警告区提示；
- 范例每次只按目标岗位相关度挑选最多 3 个、合计 4000 字；
- 范例可在文件开头用 front matter 声明适用方向与优先级：

  ---
  role: 后端
  keywords: Java, Spring Boot, Redis
  priority: 5
  ---

改文件后无需改代码，下一次生成简历自动生效（按 mtime 缓存）。
范例只提供结构与措辞参考，任何事实（公司/学校/数字）都不得复制到用户简历。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge" / "resume"
RULES_FILE = "rules.md"
PACKAGING_FILE = "packaging.md"
STYLE_FILE = "style.md"
HR_FILE = "hr_view.md"
EXAMPLES_DIR = "examples"
TEXT_SUFFIXES = {".md", ".txt", ".markdown"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
RULES_MAX_CHARS = 4000
PACKAGING_MAX_CHARS = 4000
STYLE_MAX_CHARS = 4000
HR_MAX_CHARS = 4000
EXAMPLES_MAX_CHARS = 6000       # load_resume_knowledge 返回的完整范例（管理/测试用）
EXAMPLES_PROMPT_MAX_CHARS = 4000  # 单次提示词里的范例预算
EXAMPLES_PER_PROMPT = 3          # 单次提示词里的范例数量上限

_CACHE: dict[str, tuple[tuple, dict]] = {}


def _ocr_image(path: Path) -> tuple[str, list[str]]:
    """图片范例 OCR：依赖缺失时返回提示而不是抛错，保证主流程可用。"""
    try:
        import pytesseract  # type: ignore[import-not-found]
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return "", [f"范例图片 {path.name} 需要可选依赖 pytesseract + Pillow，已跳过"]
    try:
        text = pytesseract.image_to_string(Image.open(path), lang="chi_sim+eng")
    except Exception as exc:  # noqa: BLE001
        return "", [f"范例图片 {path.name} OCR 识别失败：{exc}"]
    if not text.strip():
        return "", [f"范例图片 {path.name} 未识别到文字"]
    return text, []


def _example_files(base: Path) -> list[Path]:
    directory = base / EXAMPLES_DIR
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES | IMAGE_SUFFIXES
    )


def _signature(base: Path) -> tuple:
    """知识库文件快照，用于按修改时间失效缓存。"""
    entries: list[tuple] = []
    for name in (RULES_FILE, PACKAGING_FILE, STYLE_FILE, HR_FILE):
        path = base / name
        if path.is_file():
            stat = path.stat()
            entries.append((path.name, stat.st_mtime_ns, stat.st_size))
    for path in _example_files(base):
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append((path.name, stat.st_mtime_ns, stat.st_size))
    return tuple(entries)


def _read_text_file(path: Path, warnings: list[str]) -> str:
    """按 UTF-8 / GBK 读取文本；编码不明时容错并提示，避免静默乱码。"""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        warnings.append(f"读取 {path.name} 失败：{exc}")
        return ""
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    warnings.append(f"{path.name} 不是 UTF-8/GBK 编码，已容错读取；建议另存为 UTF-8")
    return raw.decode("utf-8", errors="replace")


def _read_text(base: Path, name: str, limit: int, warnings: list[str]) -> str:
    path = base / name
    if not path.is_file():
        return ""
    text = _read_text_file(path, warnings).strip()
    if len(text) > limit:
        text = text[:limit] + "\n（内容已截断）"
        warnings.append(f"{name} 超过 {limit} 字，已截断；建议精简或合并重复条目")
    return text


def _parse_example(path: Path, text: str) -> dict:
    """解析范例：可选 front matter 声明 role/keywords/priority，正文原样保留。"""
    meta: dict[str, str] = {}
    body = text.strip()
    if body.startswith("---"):
        chunks = body.split("---", 2)
        if len(chunks) == 3:
            for line in chunks[1].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip().lower()] = value.strip()
            body = chunks[2].strip()
    try:
        priority = int(meta.get("priority", "0") or 0)
    except ValueError:
        priority = 0
    keywords = [
        item.strip()
        for item in meta.get("keywords", "").replace("，", ",").split(",")
        if item.strip()
    ]
    return {
        "name": path.name,
        "title": path.stem,
        "role": meta.get("role", ""),
        "keywords": keywords,
        "priority": priority,
        "text": body,
    }


def _format_example(item: dict) -> str:
    return f"### 范例：{item.get('title', '')}\n{item.get('text', '')}"


def _version(knowledge: dict) -> str:
    """知识库内容指纹，便于定位某次简历用的是哪版细则与范例。"""
    payload = "\n".join(
        [
            knowledge.get("guidelines", ""),
            knowledge.get("packaging", ""),
            knowledge.get("style_guide", ""),
            knowledge.get("hr_view", ""),
        ]
        + [item.get("text", "") for item in knowledge.get("example_items", [])]
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


_ASCII_KEYWORD_RE = re.compile(r"[A-Za-z0-9+#.\- ]+")


def _contains_keyword(word: str, text: str) -> bool:
    """英文/技术关键词按词边界匹配，避免 Java 命中 JavaScript。"""
    word = str(word or "").strip()
    text = str(text or "")
    if not word:
        return False
    if _ASCII_KEYWORD_RE.fullmatch(word):
        return bool(re.search(
            rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])",
            text, flags=re.IGNORECASE,
        ))
    return word.casefold() in text.casefold()


def _wanted_words(jd: dict) -> list[str]:
    words = [str(jd.get("title") or "")] + [str(skill) for skill in jd.get("skills") or []]
    return [word.strip() for word in words if len(word.strip()) >= 2]


def _matches(item: dict, wanted: list[str], jd: dict | None = None) -> bool:
    tags = " ".join(item.get("keywords") or [])
    body = f"{item.get('role', '')} {item.get('text', '')}"
    hits = [
        word for word in wanted
        if _contains_keyword(word, tags) or _contains_keyword(word, body)
    ]
    if not hits:
        return False
    # 范例声明了方向时，优先方向命中的；方向不命中则要求至少 2 个关键词命中，
    # 避免「Python」一个词就把后端范例带进 AI 岗位
    role_words = [
        word for word in re.split(r"[\s/、,，|]+", str(item.get("role") or ""))
        if len(word) >= 2
    ]
    if jd and role_words:
        haystack = " ".join(
            [str(jd.get("title") or "")]
            + [str(skill) for skill in jd.get("skills") or []]
        )
        if not any(_contains_keyword(word, haystack) for word in role_words):
            return len(hits) >= 2
    return True


def _relevance(item: dict, jd: dict) -> int:
    """范例与目标岗位的相关度：优先级 + 关键词/技能命中。"""
    wanted = _wanted_words(jd)
    score = int(item.get("priority") or 0) * 10
    if not wanted:
        return score
    body = f"{item.get('role', '')} {item.get('text', '')}"
    tags = " ".join(item.get("keywords") or [])
    for word in wanted:
        if _contains_keyword(word, tags):
            score += 6
        elif _contains_keyword(word, body):
            score += 3
    return score


def _read_knowledge(base: Path) -> dict:
    warnings: list[str] = []
    sources: list[str] = []

    guidelines = _read_text(base, RULES_FILE, RULES_MAX_CHARS, warnings)
    packaging = _read_text(base, PACKAGING_FILE, PACKAGING_MAX_CHARS, warnings)
    style_guide = _read_text(base, STYLE_FILE, STYLE_MAX_CHARS, warnings)
    hr_view = _read_text(base, HR_FILE, HR_MAX_CHARS, warnings)
    for name, text in (
        (RULES_FILE, guidelines),
        (PACKAGING_FILE, packaging),
        (STYLE_FILE, style_guide),
        (HR_FILE, hr_view),
    ):
        if text:
            sources.append(name)

    items: list[dict] = []
    for path in _example_files(base):
        if path.suffix.lower() in IMAGE_SUFFIXES:
            text, notes = _ocr_image(path)
            warnings.extend(notes)
        else:
            text = _read_text_file(path, warnings)
        text = text.strip()
        if not text:
            continue
        sources.append(path.name)
        items.append(_parse_example(path, text))

    examples = "\n\n".join(_format_example(item) for item in items)
    if len(examples) > EXAMPLES_MAX_CHARS:
        examples = examples[:EXAMPLES_MAX_CHARS] + "\n（范例已截断）"
    knowledge = {
        "guidelines": guidelines,
        "packaging": packaging,
        "style_guide": style_guide,
        "hr_view": hr_view,
        "examples": examples,
        "example_items": items,
        "warnings": warnings,
        "sources": sources,
    }
    knowledge["version"] = _version(knowledge)
    return knowledge


def _relevance(item: dict, jd: dict) -> int:
    """范例与目标岗位的相关度：优先级 + 关键词/技能命中。"""
    wanted = _wanted_words(jd)
    score = int(item.get("priority") or 0) * 10
    if not wanted:
        return score
    body = f"{item.get('role', '')} {item.get('text', '')}"
    tags = " ".join(item.get("keywords") or [])
    for word in wanted:
        if _contains_keyword(word, tags):
            score += 6
        elif _contains_keyword(word, body):
            score += 3
    return score


def select_example_texts(knowledge: dict, jd: dict | None = None,
                         limit: int = EXAMPLES_PER_PROMPT,
                         max_chars: int = EXAMPLES_PROMPT_MAX_CHARS) -> str:
    """按目标岗位相关度挑选范例，保证注入提示词的长度有上限。"""
    items = knowledge.get("example_items") or []
    if not items:
        return str(knowledge.get("examples") or "")
    wanted = _wanted_words(jd or {})
    if wanted:
        matched = [item for item in items if _matches(item, wanted, jd or {})]
        if not matched:
            # 没有任何范例与岗位相关时宁可不注入，避免研发范例误导非研发岗位
            return ""
        items = matched
    ranked = sorted(items, key=lambda item: -_relevance(item, jd or {}))
    chosen: list[str] = []
    used = 0
    for item in ranked:
        block = _format_example(item)
        if chosen and used + len(block) > max_chars:
            continue
        if not chosen and len(block) > max_chars:
            block = block[:max_chars] + "\n（范例已截断）"
        chosen.append(block)
        used += len(block)
        if len(chosen) >= limit:
            break
    return "\n\n".join(chosen)


def example_titles(text: str) -> list[str]:
    """从已选范例文本中提取标题，用于记录本次实际使用了哪些范例。"""
    prefix = "### 范例："
    return [
        line[len(prefix):].strip()
        for line in str(text or "").splitlines()
        if line.startswith(prefix)
    ]


def _copy(knowledge: dict) -> dict:
    return {
        "guidelines": knowledge.get("guidelines", ""),
        "packaging": knowledge.get("packaging", ""),
        "style_guide": knowledge.get("style_guide", ""),
        "hr_view": knowledge.get("hr_view", ""),
        "examples": knowledge.get("examples", ""),
        "example_items": [
            {**item, "keywords": list(item.get("keywords") or [])}
            for item in knowledge.get("example_items", [])
        ],
        "warnings": list(knowledge.get("warnings", [])),
        "sources": list(knowledge.get("sources", [])),
        "version": knowledge.get("version", ""),
    }


def load_resume_knowledge(base_dir: str | Path | None = None) -> dict:
    """读取写作细则与范例；目录缺失时返回空内容，不抛异常。"""
    base = Path(base_dir) if base_dir is not None else KNOWLEDGE_DIR
    try:
        key = str(base.resolve())
    except OSError:
        key = str(base)
    signature = _signature(base)
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return _copy(cached[1])
    knowledge = _read_knowledge(base)
    _CACHE[key] = (signature, knowledge)
    return _copy(knowledge)


__all__ = [
    "KNOWLEDGE_DIR",
    "example_titles",
    "load_resume_knowledge",
    "select_example_texts",
]
