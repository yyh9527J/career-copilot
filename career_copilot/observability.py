"""轻量可观测性：SQLite 运行记录 + 节点 span。

目标不是替代 OpenTelemetry，而是让本地单机也能回答：
- 这次生成耗时多少、成功还是失败；
- 哪个节点慢；
- p50/p95、token 和粗略成本是多少。

所有写入失败都不应影响主流程，因此调用方捕获异常后继续。
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * ratio)))
    return float(ordered[index])


class TraceStore:
    """线程安全的 SQLite trace 存储；每个操作使用短连接。"""

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS trace_runs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running',
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    duration_ms REAL NOT NULL DEFAULT 0,
                    input_summary TEXT NOT NULL DEFAULT '',
                    output_summary TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    tokens_in INTEGER NOT NULL DEFAULT 0,
                    tokens_out INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS trace_spans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    node TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'ok',
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    duration_ms REAL NOT NULL DEFAULT 0,
                    meta TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_trace_spans_run ON trace_spans(run_id);
                """
            )

    def start_run(self, kind: str, input_summary: str = "") -> str:
        run_id = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO trace_runs (id, kind, started_at, input_summary) VALUES (?, ?, ?, ?)",
                (run_id, kind, _now(), input_summary[:2000]),
            )
        return run_id

    def finish_run(
        self,
        run_id: str,
        *,
        status: str = "ok",
        output_summary: str = "",
        error: str = "",
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT started_at FROM trace_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return
            started = time.mktime(time.strptime(row["started_at"], "%Y-%m-%dT%H:%M:%S.%f"))
            duration_ms = max(0.0, (time.time() - started) * 1000)
            conn.execute(
                """
                UPDATE trace_runs
                SET status = ?, finished_at = ?, duration_ms = ?, output_summary = ?,
                    error = ?, tokens_in = ?, tokens_out = ?, cost_usd = ?
                WHERE id = ?
                """,
                (
                    status, _now(), duration_ms, output_summary[:2000], error[:2000],
                    int(tokens_in), int(tokens_out), float(cost_usd), run_id,
                ),
            )

    @contextmanager
    def span(self, run_id: str, node: str, **meta: Any) -> Iterator[dict]:
        started = time.perf_counter()
        payload = dict(meta)
        try:
            yield payload
        except Exception as exc:
            payload["error"] = str(exc)[:500]
            raise
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            status = "error" if payload.get("error") else "ok"
            try:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO trace_spans
                            (run_id, node, status, started_at, finished_at, duration_ms, meta)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id, node, status, _now(), _now(), duration_ms,
                            json.dumps(payload, ensure_ascii=False)[:2000],
                        ),
                    )
            except sqlite3.Error:
                pass

    def metrics(self, limit: int = 100) -> dict[str, Any]:
        with self._connect() as conn:
            runs = conn.execute(
                "SELECT * FROM trace_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
            spans = conn.execute(
                """
                SELECT node, status, duration_ms FROM trace_spans
                WHERE run_id IN (SELECT id FROM trace_runs ORDER BY started_at DESC LIMIT ?)
                """,
                (limit,),
            ).fetchall()
        durations = [float(r["duration_ms"]) for r in runs if r["status"] != "running"]
        success = [r for r in runs if r["status"] == "ok"]
        by_node: dict[str, list[float]] = {}
        for row in spans:
            by_node.setdefault(row["node"], []).append(float(row["duration_ms"]))
        return {
            "runs": len(runs),
            "spans": len(spans),
            "success_rate": round(len(success) / len(runs), 3) if runs else 0.0,
            "p50_ms": round(_percentile(durations, 0.5), 1),
            "p95_ms": round(_percentile(durations, 0.95), 1),
            "avg_tokens_in": round(
                sum(int(r["tokens_in"]) for r in runs) / len(runs), 1
            ) if runs else 0.0,
            "avg_tokens_out": round(
                sum(int(r["tokens_out"]) for r in runs) / len(runs), 1
            ) if runs else 0.0,
            "avg_cost_usd": round(
                sum(float(r["cost_usd"]) for r in runs) / len(runs), 6
            ) if runs else 0.0,
            "nodes": {
                node: {
                    "count": len(values),
                    "p50_ms": round(_percentile(values, 0.5), 1),
                    "p95_ms": round(_percentile(values, 0.95), 1),
                }
                for node, values in sorted(by_node.items())
            },
        }

    def recent_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trace_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]
