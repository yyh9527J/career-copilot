"""本地漏斗埋点：不上传、不做用户画像，只回答“搜索后有没有生成/下载”。

单机产品先把决策链路跑通：搜索 → 生成 → 下载 → 投递。数据写进同一个
SQLite，开发者可以在 /analytics/funnel 看到转化，不需要引入第三方 SDK。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

CORE_EVENTS = ("search", "resume", "download", "applied")

# 前端只允许上报这些“界面动作”；下载/成功等以后端为准，避免同一动作重复计数。
CLIENT_EVENTS = (
    "session_start",
    "job_viewed",
    "generate_started",
    "generate_failed",
    "feedback_submitted",
)

EVENTS = CORE_EVENTS + CLIENT_EVENTS


class FunnelStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS funnel_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    session_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    meta TEXT DEFAULT '{}'
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_funnel_name_time "
                "ON funnel_events(name, created_at)"
            )

    def record(self, name: str, session_id: str = "", **meta: Any) -> None:
        if name not in EVENTS:
            raise ValueError(f"未知事件：{name}")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO funnel_events(name, session_id, created_at, meta) "
                "VALUES (?, ?, ?, ?)",
                (
                    name,
                    session_id or "",
                    datetime.now().isoformat(timespec="seconds"),
                    json.dumps(meta, ensure_ascii=False)[:2000],
                ),
            )

    def summary(self, days: int = 30) -> dict:
        since = (datetime.now() - timedelta(days=max(1, days))).isoformat(
            timespec="seconds"
        )
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name, COUNT(*) AS n FROM funnel_events "
                "WHERE created_at >= ? GROUP BY name",
                (since,),
            ).fetchall()
            session_rows = conn.execute(
                "SELECT name, COUNT(DISTINCT session_id) AS n FROM funnel_events "
                "WHERE created_at >= ? AND session_id != '' GROUP BY name",
                (since,),
            ).fetchall()
            unique = conn.execute(
                "SELECT COUNT(DISTINCT session_id) AS n FROM funnel_events "
                "WHERE created_at >= ? AND session_id != ''",
                (since,),
            ).fetchone()["n"]
        counts = {name: 0 for name in EVENTS}
        for row in rows:
            counts[row["name"]] = int(row["n"])
        funnel = {name: 0 for name in EVENTS}
        for row in session_rows:
            funnel[row["name"]] = int(row["n"])
        search = counts["search"]
        return {
            "window_days": days,
            # 兼容旧调用方：events 只保留原来的 4 个业务事件。
            "events": {name: counts[name] for name in CORE_EVENTS},
            # 新漏斗按 session 去重；事件总数在 events 里，避免重复点击放大转化率。
            "funnel": funnel,
            "unique_sessions": int(unique),
            "conversion": {
                "search_to_resume": round(counts["resume"] / search, 3) if search else 0,
                "resume_to_download": round(counts["download"] / counts["resume"], 3)
                if counts["resume"]
                else 0,
                "resume_to_applied": round(counts["applied"] / counts["resume"], 3)
                if counts["resume"]
                else 0,
            },
            "empty": not any(counts.values()),
        }

    def recent(self, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name, session_id, created_at, meta FROM funnel_events "
                "ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(row) for row in rows]
