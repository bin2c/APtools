"""SQLite checkpoint adapter compatible with the host's ``auto_task_checkpoints`` table."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS auto_task_checkpoints (
    task_id TEXT PRIMARY KEY,
    task_name TEXT NOT NULL,
    step_index INTEGER NOT NULL DEFAULT 0,
    total_steps INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
)
"""


def default_db_path() -> Path:
    explicit = os.environ.get("APTOOLS_DB_PATH")
    if explicit:
        return Path(explicit)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "com.aptools.desktop" / "aptools.db"


class CheckpointStore:
    """Thread-safe checkpoint persistence with JSON-encoded detail strings."""

    def __init__(self, db_path: Path | str | None = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(CREATE_SQL)

    def save(
        self,
        task_id: str,
        task_name: str,
        step_index: int,
        total_steps: int,
        state: str,
        detail: dict[str, Any] | str | None = None,
        *,
        detail_max_chars: int = 4000,
    ) -> None:
        if isinstance(detail, str):
            detail_text = detail
        elif detail is None:
            detail_text = ""
        else:
            detail_text = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
        detail_text = detail_text[: max(16, int(detail_max_chars))]
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO auto_task_checkpoints
                    (task_id, task_name, step_index, total_steps, state, detail, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    task_name = excluded.task_name,
                    step_index = excluded.step_index,
                    total_steps = excluded.total_steps,
                    state = excluded.state,
                    detail = excluded.detail,
                    updated_at = excluded.updated_at
                """,
                (task_id, task_name, max(0, int(step_index)), max(0, int(total_steps)), state, detail_text, now),
            )

    def load(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT task_id, task_name, step_index, total_steps, state, detail, updated_at "
                "FROM auto_task_checkpoints WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        if row is None:
            return None
        record = dict(row)
        try:
            record["detailParsed"] = json.loads(record["detail"]) if record["detail"] else {}
        except (TypeError, ValueError):
            record["detailParsed"] = {}
        return record

    def list(self, prefix: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if prefix:
                rows = self._conn.execute(
                    "SELECT task_id, task_name, step_index, total_steps, state, detail, updated_at "
                    "FROM auto_task_checkpoints WHERE task_id LIKE ? ORDER BY updated_at DESC",
                    (prefix + "%",),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT task_id, task_name, step_index, total_steps, state, detail, updated_at "
                    "FROM auto_task_checkpoints ORDER BY updated_at DESC"
                ).fetchall()
        return [dict(row) for row in rows]

    def clear(self, task_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM auto_task_checkpoints WHERE task_id = ?", (task_id,))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
