"""用户模板库：把上传过的模板存档，供「简历模板」下拉框反复选择。

存储位置：``data/templates/``，与上传文件同目录；``registry.json`` 记录
模板 id、名称、相对路径与时间。所有路径都限制在该目录内，避免越权读取。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

REGISTRY_NAME = "registry.json"
TEMPLATE_ID_PREFIX = "tpl_"


def store_dir(settings) -> Path:
    """模板库根目录（项目内 data/templates）。"""
    base = Path(settings.root_path) / "data" / "templates"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _registry_path(base: Path) -> Path:
    return base / REGISTRY_NAME


def _read_entries(base: Path) -> list[dict]:
    path = _registry_path(base)
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = payload.get("templates") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return []
    return [item for item in entries if isinstance(item, dict) and item.get("id")]


def _write_entries(base: Path, entries: list[dict]) -> None:
    path = _registry_path(base)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps({"templates": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)


def _safe_target(base: Path, relative: str) -> Path | None:
    try:
        candidate = (base / relative).resolve()
    except OSError:
        return None
    root = base.resolve()
    if candidate == root or root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def list_user_templates(base: Path) -> list[dict]:
    """列出仍然存在的用户模板（按创建时间倒序）。"""
    entries = []
    for entry in _read_entries(base):
        target = _safe_target(base, str(entry.get("path") or ""))
        if target is None:
            continue
        preview = _safe_target(base, str(entry.get("preview") or ""))
        entries.append({
            "id": entry["id"],
            "name": str(entry.get("name") or target.name),
            "path": str(entry.get("path") or ""),
            "suffix": str(entry.get("suffix") or target.suffix),
            "created_at": str(entry.get("created_at") or ""),
            "kind": "custom",
            "preview": str(entry.get("preview") or "") if preview else "",
            "sections": list(entry.get("sections") or []),
            "field_labels": list(entry.get("field_labels") or []),
        })
    entries.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return entries


def register_user_template(base: Path, path: Path, name: str = "",
                           preview: str = "", sections: list[str] | None = None,
                           field_labels: list[str] | None = None) -> dict:
    """把已保存到模板库的文件登记为一个可选模板。"""
    base = base.resolve()
    target = path.resolve()
    if base not in target.parents:
        raise ValueError("模板文件必须位于模板库目录内")
    entries = _read_entries(base)
    entry = {
        "id": f"{TEMPLATE_ID_PREFIX}{uuid.uuid4().hex[:12]}",
        "name": (name or target.name).strip()[:80] or target.name,
        "path": str(target.relative_to(base)),
        "suffix": target.suffix.lower(),
        "preview": str(preview or ""),
        "sections": list(sections or [])[:20],
        "field_labels": list(field_labels or [])[:30],
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    entries.append(entry)
    _write_entries(base, entries)
    return entry


def resolve_user_template(base: Path, template_id: str) -> Path | None:
    """按 id 找到模板文件；不存在或越界返回 None。"""
    if not template_id:
        return None
    for entry in _read_entries(base):
        if entry.get("id") != template_id:
            continue
        return _safe_target(base, str(entry.get("path") or ""))
    return None


def resolve_user_template_preview(base: Path, template_id: str) -> Path | None:
    """按 id 找到上传模板的预览图；没有预览返回 None。"""
    if not template_id:
        return None
    for entry in _read_entries(base):
        if entry.get("id") != template_id:
            continue
        return _safe_target(base, str(entry.get("preview") or ""))
    return None


def delete_user_template(base: Path, template_id: str) -> bool:
    """删除模板记录及其原件/预览图；内置模板不经过这里。"""
    entries = _read_entries(base)
    target = next((entry for entry in entries if entry.get("id") == template_id), None)
    if target is None:
        return False
    remaining = [entry for entry in entries if entry.get("id") != template_id]
    _write_entries(base, remaining)

    # 其他记录若仍引用同一文件则不删，避免误删
    in_use = {
        str(entry.get(key) or "")
        for entry in remaining
        for key in ("path", "preview")
    }
    for key in ("path", "preview"):
        relative = str(target.get(key) or "")
        if not relative or relative in in_use:
            continue
        path = _safe_target(base, relative)
        if path is not None:
            try:
                path.unlink()
            except OSError:
                pass
    return True


__all__ = [
    "delete_user_template",
    "list_user_templates",
    "register_user_template",
    "resolve_user_template",
    "resolve_user_template_preview",
    "store_dir",
]
