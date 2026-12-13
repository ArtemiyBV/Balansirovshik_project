

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

class HistoryStore:


    def __init__(self, path: str | Path, retention_days: int = 30) -> None:
        self.path = Path(path)
        self.retention_days = max(1, int(retention_days))
        self._append_count = 0
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=10)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(








        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_history_kind_time
            ON history(kind, timestamp)
            """
        )
        return connection

    def append(self, kind: str, entry: dict[str, Any]) -> None:
        timestamp_value = entry.get("timestamp")
        timestamp = time.time() if timestamp_value is None else float(timestamp_value)
        payload = json.dumps(
            entry,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )

        with self._lock:
            connection = self._connect()
            try:
                with connection:
                    connection.execute(
                        "INSERT INTO history(kind, timestamp, payload) VALUES (?, ?, ?)",
                        (kind, timestamp, payload),
                    )
                    self._append_count += 1
                    if self._append_count % 100 == 0:
                        cutoff = time.time() - self.retention_days * 86400
                        connection.execute(
                            "DELETE FROM history WHERE timestamp < ?",
                            (cutoff,),
                        )
            finally:
                connection.close()

    def recent(
        self,
        kind: str,
        since: float | None = None,
        limit: int = 5000,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 10000))
        safe_offset = max(0, int(offset))
        connection = self._connect()
        try:
            if since is None:
                rows = connection.execute(
                    """
                    SELECT payload
                    FROM history
                    WHERE kind = ?
                    ORDER BY timestamp DESC, id DESC
                    LIMIT ? OFFSET ?
                    """,
                    (kind, safe_limit, safe_offset),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT payload
                    FROM history
                    WHERE kind = ? AND timestamp >= ?
                    ORDER BY timestamp DESC, id DESC
                    LIMIT ? OFFSET ?
                    """,
                    (kind, float(since), safe_limit, safe_offset),
                ).fetchall()
        finally:
            connection.close()

        records: list[dict[str, Any]] = []
        for (payload,) in reversed(rows):
            try:
                record = json.loads(payload)
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(record, dict):
                records.append(record)

        return records

    def sampled(
        self,
        kind: str,
        since: float,
        limit: int = 2500,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 10000))
        connection = self._connect()
        try:
            count, latest_timestamp = connection.execute(
                """
                SELECT COUNT(*), MAX(timestamp)
                FROM history
                WHERE kind = ? AND timestamp >= ?
                """,
                (kind, float(since)),
            ).fetchone()

            if not count:
                return []

            if count <= safe_limit:
                rows = connection.execute(
                    """
                    SELECT payload
                    FROM history
                    WHERE kind = ? AND timestamp >= ?
                    ORDER BY timestamp ASC, id ASC
                    """,
                    (kind, float(since)),
                ).fetchall()
            elif safe_limit == 1:
                rows = connection.execute(
                    """
                    SELECT payload
                    FROM history
                    WHERE kind = ? AND timestamp >= ?
                    ORDER BY timestamp DESC, id DESC
                    LIMIT 1
                    """,
                    (kind, float(since)),
                ).fetchall()
            else:
                span = max(1.0, float(latest_timestamp) - float(since))
                bucket_width = max(0.001, span / (safe_limit - 1))
                rows = connection.execute(
                    """
                    WITH ranked AS (
                        SELECT
                            payload,
                            timestamp,
                            id,
                            ROW_NUMBER() OVER (
                                PARTITION BY CAST((timestamp - ?) / ? AS INTEGER)
                                ORDER BY timestamp ASC, id ASC
                            ) AS row_number
                        FROM history
                        WHERE kind = ? AND timestamp >= ?
                    )
                    SELECT payload
                    FROM ranked
                    WHERE row_number = 1
                    ORDER BY timestamp ASC, id ASC
                    LIMIT ?
                    """,
                    (float(since), bucket_width, kind, float(since), safe_limit),
                ).fetchall()
        finally:
            connection.close()

        records: list[dict[str, Any]] = []
        for (payload,) in rows:
            try:
                record = json.loads(payload)
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(record, dict):
                records.append(record)

        return records

