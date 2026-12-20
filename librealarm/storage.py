from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .models import DataEvent, Reading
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
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurred_at TEXT NOT NULL,
                    category TEXT NOT NULL,
                    details TEXT NOT NULL,
                    carbohydrates_g REAL,
                    bread_units REAL,
                    insulin_units REAL,
                    insulin_name TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_occurred_at ON events(occurred_at)"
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

    def all_readings(self) -> tuple[Reading, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT timestamp, value_mg_dl, trend FROM readings ORDER BY timestamp ASC"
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

    def save_event(self, event: DataEvent) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO events(
                    occurred_at, category, details, carbohydrates_g,
                    bread_units, insulin_units, insulin_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.occurred_at.isoformat(),
                    event.category,
                    event.details,
                    event.carbohydrates_g,
                    event.bread_units,
                    event.insulin_units,
                    event.insulin_name,
                ),
            )

    def recent_events(self, limit: int = 250) -> tuple[DataEvent, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT occurred_at, category, details, carbohydrates_g,
                       bread_units, insulin_units, insulin_name
                FROM events ORDER BY occurred_at DESC, id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return tuple(
            DataEvent(
                occurred_at=datetime.fromisoformat(row[0]),
                category=row[1],
                details=row[2],
                carbohydrates_g=row[3],
                bread_units=row[4],
                insulin_units=row[5],
                insulin_name=row[6] or "",
            )
            for row in rows
        )

    def all_events(self) -> tuple[DataEvent, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT occurred_at, category, details, carbohydrates_g,
                       bread_units, insulin_units, insulin_name
                FROM events ORDER BY occurred_at, id
                """
            ).fetchall()
        return tuple(
            DataEvent(
                occurred_at=datetime.fromisoformat(row[0]),
                category=row[1],
                details=row[2],
                carbohydrates_g=row[3],
                bread_units=row[4],
                insulin_units=row[5],
                insulin_name=row[6] or "",
            )
            for row in rows
        )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)
