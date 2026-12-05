"""SQLite 持久化：通用网页结果去重、更新和搜索运行记录。"""

import json
import sqlite3
from pathlib import Path

from career_copilot.utils import now_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL, external_id TEXT NOT NULL,
    category TEXT NOT NULL, query TEXT NOT NULL,
    title TEXT NOT NULL, url TEXT NOT NULL,
    site_name TEXT, snippet TEXT, summary TEXT, published_at TEXT,
    fetched_at TEXT, first_seen_at TEXT, last_seen_at TEXT, raw_json TEXT,
    UNIQUE(source, external_id)
);
CREATE TABLE IF NOT EXISTS search_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT, query TEXT, category TEXT, result_limit INTEGER, freshness TEXT,
    started_at TEXT, finished_at TEXT, inserted INTEGER, updated INTEGER,
    status TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS imported_jds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company TEXT DEFAULT '',
    title TEXT NOT NULL,
    city TEXT DEFAULT '',
    salary TEXT DEFAULT '',
    skills_json TEXT DEFAULT '[]',
    responsibilities_json TEXT DEFAULT '[]',
    requirements_json TEXT DEFAULT '[]',
    raw_text TEXT DEFAULT '',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS job_feedback (
    external_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL DEFAULT 'default',
    url TEXT NOT NULL DEFAULT '',
    title TEXT DEFAULT '',
    company TEXT DEFAULT '',
    status TEXT NOT NULL,
    note TEXT DEFAULT '',
    created_at TEXT,
    updated_at TEXT,
    PRIMARY KEY (external_id, candidate_id)
);
"""

FEEDBACK_STATUSES = {"applied", "skipped", "prepared"}


class SearchRepository:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate_feedback(conn)

    @staticmethod
    def _migrate_feedback(conn: sqlite3.Connection) -> None:
        """旧版本 job_feedback 只有 external_id 主键，迁移为按候选人隔离。"""
        columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(job_feedback)").fetchall()
        }
        if "candidate_id" in columns:
            return
        conn.execute("ALTER TABLE job_feedback RENAME TO job_feedback_legacy")
        conn.execute(
            """
            CREATE TABLE job_feedback (
                external_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL DEFAULT 'default',
                url TEXT NOT NULL DEFAULT '',
                title TEXT DEFAULT '',
                company TEXT DEFAULT '',
                status TEXT NOT NULL,
                note TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT,
                PRIMARY KEY (external_id, candidate_id)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO job_feedback (
                external_id, candidate_id, url, title, company, status, note,
                created_at, updated_at
            )
            SELECT external_id, 'default', url, title, company, status, note,
                   created_at, updated_at
            FROM job_feedback_legacy
            """
        )
        conn.execute("DROP TABLE job_feedback_legacy")

    def connect(self) -> sqlite3.Connection:
        # WAL 允许并发读写；busy_timeout 避免多会话同时写入时报 database is locked
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def save_results(
        self,
        results: list[dict],
        query: str,
        category: str,
        limit: int,
        freshness: str,
    ) -> tuple[int, int]:
        if not results:
            raise ValueError("没有可保存的搜索结果")
        inserted = 0
        updated = 0
        started_at = now_text()
        with self.connect() as conn:
            for result in results:
                identity = (result["source"], result["external_id"])
                row = conn.execute(
                    "SELECT id FROM results WHERE source = ? AND external_id = ?", identity
                ).fetchone()
                values = (
                    result["category"], result["query"], result["title"], result["url"],
                    result.get("site_name", ""), result.get("snippet", ""),
                    result.get("summary", ""), result.get("published_at", ""),
                    result["fetched_at"], result.get("raw_json", ""), result["fetched_at"],
                )
                if row:
                    conn.execute(
                        """
                        UPDATE results SET category=?, query=?, title=?, url=?, site_name=?,
                            snippet=?, summary=?, published_at=?, fetched_at=?, raw_json=?,
                            last_seen_at=? WHERE source=? AND external_id=?
                        """,
                        (*values, *identity),
                    )
                    updated += 1
                else:
                    conn.execute(
                        """
                        INSERT INTO results (
                            source, external_id, category, query, title, url, site_name,
                            snippet, summary, published_at, fetched_at, raw_json,
                            first_seen_at, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            *identity, result["category"], result["query"], result["title"],
                            result["url"], result.get("site_name", ""),
                            result.get("snippet", ""), result.get("summary", ""),
                            result.get("published_at", ""), result["fetched_at"],
                            result.get("raw_json", ""), result["fetched_at"],
                            result["fetched_at"],
                        ),
                    )
                    inserted += 1
            self._insert_run(
                conn, results[0]["source"], query, category, limit, freshness,
                started_at, inserted, updated, "ok", "",
            )
        return inserted, updated

    def record_run(
        self,
        source: str,
        query: str,
        category: str,
        limit: int,
        freshness: str,
        started_at: str,
        status: str,
        error: str = "",
    ) -> None:
        with self.connect() as conn:
            self._insert_run(
                conn, source, query, category, limit, freshness,
                started_at, 0, 0, status, error[:500],
            )

    @staticmethod
    def _insert_run(
        conn: sqlite3.Connection,
        source: str,
        query: str,
        category: str,
        limit: int,
        freshness: str,
        started_at: str,
        inserted: int,
        updated: int,
        status: str,
        error: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO search_runs (
                source, query, category, result_limit, freshness, started_at, finished_at,
                inserted, updated, status, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source, query, category, limit, freshness, started_at, now_text(),
                inserted, updated, status, error,
            ),
        )

    def count(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS total FROM results").fetchone()
        return int(row["total"])

    def list_results(self, limit: int | None = None) -> list[dict]:
        sql = "SELECT * FROM results ORDER BY id DESC"
        params = []
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    # ---------- 历史与投递状态 ----------

    def seen_map(self, external_ids: list[str]) -> dict[str, dict]:
        """按 external_id 汇总历史：第一次/最近一次搜到的时间。

        同一 URL 可能来自不同搜索源（results 唯一键含 source），这里按
        external_id 聚合，跨搜索源也能认出「搜到过」。
        """
        ids = [str(item) for item in external_ids if str(item)]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT external_id,
                       MIN(first_seen_at) AS first_seen_at,
                       MAX(last_seen_at) AS last_seen_at
                FROM results
                WHERE external_id IN ({placeholders})
                GROUP BY external_id
                """,
                ids,
            ).fetchall()
        return {
            row["external_id"]: {
                "first_seen_at": row["first_seen_at"] or "",
                "last_seen_at": row["last_seen_at"] or "",
            }
            for row in rows
        }

    def feedback_map(self, external_ids: list[str],
                     candidate_id: str = "default") -> dict[str, dict]:
        ids = [str(item) for item in external_ids if str(item)]
        if not ids:
            return {}
        candidate_id = str(candidate_id or "default")
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT external_id, status, note, updated_at
                FROM job_feedback
                WHERE candidate_id = ? AND external_id IN ({placeholders})
                """,
                [candidate_id, *ids],
            ).fetchall()
        return {
            row["external_id"]: {
                "status": row["status"],
                "note": row["note"] or "",
                "updated_at": row["updated_at"] or "",
            }
            for row in rows
        }

    def feedback_records(self, candidate_id: str = "default") -> list[dict]:
        """当前候选人的投递/忽略记录，最近更新的在前。"""
        candidate_id = str(candidate_id or "default")
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT external_id, candidate_id, url, title, company, status,
                       note, created_at, updated_at
                FROM job_feedback
                WHERE candidate_id = ?
                ORDER BY updated_at DESC
                """,
                (candidate_id,),
            ).fetchall()
        return [
            {
                "external_id": row["external_id"],
                "candidate_id": row["candidate_id"] or "default",
                "url": row["url"] or "",
                "title": row["title"] or "",
                "company": row["company"] or "",
                "status": row["status"] or "",
                "note": row["note"] or "",
                "created_at": row["created_at"] or "",
                "updated_at": row["updated_at"] or "",
            }
            for row in rows
        ]

    def set_feedback(self, external_id: str, status: str, url: str = "",
                     title: str = "", company: str = "", note: str = "",
                     candidate_id: str = "default") -> None:
        """写入/更新当前候选人的投递状态（applied / skipped / prepared）。"""
        if status not in FEEDBACK_STATUSES:
            raise ValueError(f"不支持的投递状态：{status}")
        external_id = str(external_id or "").strip()
        candidate_id = str(candidate_id or "default")
        if not external_id:
            raise ValueError("external_id 不能为空")
        now = now_text()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT external_id FROM job_feedback
                WHERE external_id = ? AND candidate_id = ?
                """,
                (external_id, candidate_id),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO job_feedback (
                        external_id, candidate_id, url, title, company, status,
                        note, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (external_id, candidate_id, url, title, company, status,
                     note, now, now),
                )
            else:
                conn.execute(
                    """
                    UPDATE job_feedback
                    SET status = ?, note = ?, updated_at = ?
                    WHERE external_id = ? AND candidate_id = ?
                    """,
                    (status, note, now, external_id, candidate_id),
                )

    def clear_feedback(self, external_id: str,
                       candidate_id: str = "default") -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                """
                DELETE FROM job_feedback
                WHERE external_id = ? AND candidate_id = ?
                """,
                (external_id, str(candidate_id or "default")),
            )
        return cursor.rowcount > 0

    def save_imported_jd(self, jd: dict) -> int:
        """保存用户粘贴/上传的 JD，返回 id。"""
        title = str(jd.get("title") or "").strip()
        if not title:
            raise ValueError("JD 标题不能为空")
        with self.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO imported_jds (
                    company, title, city, salary, skills_json,
                    responsibilities_json, requirements_json, raw_text, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(jd.get("company") or ""), title, str(jd.get("city") or ""),
                    str(jd.get("salary") or ""),
                    json.dumps(jd.get("skills") or [], ensure_ascii=False),
                    json.dumps(jd.get("responsibilities") or [], ensure_ascii=False),
                    json.dumps(jd.get("requirements") or [], ensure_ascii=False),
                    str(jd.get("raw_text") or ""),
                    now_text(),
                ),
            )
            return int(cursor.lastrowid)

    def list_imported_jds(self, limit: int = 50) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM imported_jds ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._imported_row(row) for row in rows]

    def get_imported_jd(self, jd_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM imported_jds WHERE id = ?", (jd_id,)
            ).fetchone()
        return self._imported_row(row) if row else None

    def delete_imported_jd(self, jd_id: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute("DELETE FROM imported_jds WHERE id = ?", (jd_id,))
        return cursor.rowcount > 0

    @staticmethod
    def _imported_row(row: sqlite3.Row) -> dict:
        def load(value, default):
            try:
                return json.loads(value or "")
            except (TypeError, ValueError):
                return default

        return {
            "id": row["id"],
            "company": row["company"] or "",
            "title": row["title"] or "",
            "city": row["city"] or "",
            "salary": row["salary"] or "",
            "skills": load(row["skills_json"], []),
            "responsibilities": load(row["responsibilities_json"], []),
            "requirements": load(row["requirements_json"], []),
            "raw_text": row["raw_text"] or "",
            "created_at": row["created_at"] or "",
            "source": "imported",
            "url": "",
        }
