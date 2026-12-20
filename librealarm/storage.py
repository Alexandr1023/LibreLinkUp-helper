from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .models import Reading
from .paths import DATABASE_PATH


class ReadingStore:
    def __init__(self, path: Path = DATABASE_PATH) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS readings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    value_mg_dl REAL NOT NULL,
                    trend INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(timestamp, value_mg_dl)
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_readings_timestamp ON readings(timestamp)"
            )

    def save(self, readings: tuple[Reading, ...] | list[Reading]) -> None:
        if not readings:
            return
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT OR IGNORE INTO readings(timestamp, value_mg_dl, trend)
                VALUES (?, ?, ?)
                """,
                [
                    (reading.timestamp.isoformat(), reading.value_mg_dl, reading.trend)
                    for reading in readings
                ],
            )

    def recent(self, limit: int = 250) -> tuple[Reading, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT timestamp, value_mg_dl, trend FROM readings ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return tuple(
            Reading(datetime.fromisoformat(row[0]), float(row[1]), int(row[2]))
            for row in rows
        )

    def recent_hours(self, hours: int = 12) -> tuple[Reading, ...]:
        cutoff = (datetime.now() - timedelta(hours=hours)).isoformat()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT timestamp, value_mg_dl, trend
                FROM readings WHERE timestamp >= ? ORDER BY timestamp ASC
                """,
                (cutoff,),
            ).fetchall()
        return tuple(
            Reading(datetime.fromisoformat(row[0]), float(row[1]), int(row[2]))
            for row in rows
        )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)
