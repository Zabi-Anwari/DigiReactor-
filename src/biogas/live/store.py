"""SQLite storage for readings, daily totals, feed plans, forecasts and events.

One file, no server. The tables are plain SQL, so they can move to PostgreSQL when the
backend is built.
"""
from __future__ import annotations

import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from .messages import FEEDS, FeedPlan, Measurement

_FEED_COLUMNS = ", ".join(f"{f} REAL" for f in FEEDS)
_TABLES = f"""
CREATE TABLE IF NOT EXISTS readings (
    sensor TEXT, time TEXT, value REAL, source TEXT, PRIMARY KEY (sensor, time)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS daily (
    date TEXT PRIMARY KEY, gas_m3 REAL, biocng_m3 REAL, {_FEED_COLUMNS},
    status TEXT, biocng_ratio REAL, gas_hours INTEGER);
CREATE TABLE IF NOT EXISTS plans (date TEXT PRIMARY KEY, {_FEED_COLUMNS});
CREATE TABLE IF NOT EXISTS forecasts (
    issue_day TEXT, horizon INTEGER, target_day TEXT, gas_m3_day REAL, gas_low REAL,
    gas_high REAL, methane_m3_day REAL, baseline REAL, feed_plan TEXT, method TEXT,
    confidence TEXT, reasons TEXT, PRIMARY KEY (issue_day, horizon));
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, time TEXT, level TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS rejected (
    sensor TEXT, reason TEXT, count INTEGER, last_time TEXT, PRIMARY KEY (sensor, reason));
"""
DAILY = ["gas_m3", "biocng_m3", *FEEDS, "status", "biocng_ratio", "gas_hours"]


class Store:
    """Not safe for several threads by itself. LivePlant holds a lock around it."""

    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(_TABLES)
        # A random number kept in the file. The broker uses it to recognise this database.
        self.id = self.db.execute("PRAGMA user_version").fetchone()[0]
        if not self.id:
            self.id = secrets.randbelow(2**31 - 1) + 1
            self.db.execute(f"PRAGMA user_version = {self.id}")

    def close(self):
        self.db.close()

    @contextmanager
    def all_or_nothing(self):
        """Keep every change made inside, or none if it fails or the program dies."""
        self.db.execute("BEGIN")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def _put(self, table: str, row: dict):
        names = ", ".join(row)
        marks = ", ".join("?" * len(row))
        self.db.execute(
            f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({marks})", list(row.values())
        )

    # ---------------------------------------------------------------- readings
    def add_reading(self, m: Measurement):
        """A message sent twice simply replaces itself."""
        self._put("readings", {"sensor": m.sensor, "time": m.time.isoformat(),
                               "value": m.value, "source": m.source})

    def add_plan(self, plan: FeedPlan):
        for day, amounts in plan.days.items():
            self._put("plans", {"date": day.isoformat(), **amounts})

    def add_rejected(self, sensor: str, reason: str, time: str):
        self.db.execute(
            "INSERT INTO rejected VALUES (?, ?, 1, ?) ON CONFLICT (sensor, reason) "
            "DO UPDATE SET count = count + 1, last_time = excluded.last_time",
            (sensor, reason, time),
        )

    def rejected(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM rejected ORDER BY last_time DESC, sensor")
        return [dict(r) for r in rows]

    def last_heartbeat(self) -> datetime | None:
        value = self.db.execute(
            "SELECT MAX(time) FROM readings WHERE sensor = 'heartbeat'"
        ).fetchone()[0]
        return datetime.fromisoformat(value) if value else None

    def day_values(self, sensor: str, day: date) -> list[float]:
        rows = self.db.execute(
            "SELECT value FROM readings WHERE sensor = ? AND time >= ? AND time < ?",
            (sensor, day.isoformat(), (day + timedelta(days=1)).isoformat()),
        )
        return [r[0] for r in rows]

    def first_time(self, sensor: str) -> datetime | None:
        value = self.db.execute("SELECT MIN(time) FROM readings WHERE sensor = ?", (sensor,)).fetchone()[0]
        return datetime.fromisoformat(value) if value else None

    def recent_values(self, sensor: str, since: datetime, until: datetime) -> list[float]:
        rows = self.db.execute(
            "SELECT value FROM readings WHERE sensor = ? AND time > ? AND time <= ?",
            (sensor, since.isoformat(), until.isoformat()),
        )
        return [r[0] for r in rows]

    def last_value(self, sensor: str) -> float | None:
        row = self.db.execute(
            "SELECT value FROM readings WHERE sensor = ? ORDER BY time DESC LIMIT 1", (sensor,)
        ).fetchone()
        return row[0] if row else None

    def newest_run(self, sensor: str, until: datetime) -> tuple[int, datetime, datetime, float] | None:
        """How often the newest value came without a change: count, first time, last time, value."""
        first, last, count, value = self.db.execute(
            """WITH seen AS (SELECT time, value FROM readings WHERE sensor = ? AND time <= ?),
                    newest AS (SELECT value FROM seen ORDER BY time DESC LIMIT 1)
               SELECT MIN(time), MAX(time), COUNT(*), MAX(value) FROM seen
               WHERE time > COALESCE((SELECT time FROM seen WHERE value != (SELECT value FROM newest)
                                      ORDER BY time DESC LIMIT 1), '')""",
            (sensor, until.isoformat()),
        ).fetchone()
        return (count, datetime.fromisoformat(first), datetime.fromisoformat(last), value) if count else None

    def latest(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT sensor, MAX(time) AS time, value, source FROM readings GROUP BY sensor"
        )
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- days
    def put_day(self, day: date, row: dict):
        self._put("daily", {"date": day.isoformat(), **row})

    def load_history(self, table: pd.DataFrame):
        """Fill the daily table with cleaned past data."""
        columns = [c for c in DAILY if c in table]
        clean = table[columns].astype(object).where(table[columns].notna(), None)
        with self.all_or_nothing():
            for day, row in clean.iterrows():
                self.put_day(day.date(), row.to_dict())

    def last_day(self) -> date | None:
        value = self.db.execute("SELECT MAX(date) FROM daily").fetchone()[0]
        return date.fromisoformat(value) if value else None

    def days(self, count: int) -> pd.DataFrame:
        """The last `count` days, in the same shape as the training table."""
        rows = self.db.execute(
            f"SELECT date, {', '.join(DAILY)} FROM daily ORDER BY date DESC LIMIT ?", (count,)
        ).fetchall()
        table = pd.DataFrame([tuple(r) for r in rows], columns=["date", *DAILY])
        table["date"] = pd.to_datetime(table["date"])
        numbers = [c for c in DAILY if c != "status"]
        table[numbers] = table[numbers].apply(pd.to_numeric)
        return table.set_index("date").sort_index().asfreq("D")

    def plan(self, first: date, count: int) -> pd.DataFrame | None:
        """The feed plan for `count` days, or None if any day is missing."""
        rows = self.db.execute(
            f"SELECT {', '.join(FEEDS)} FROM plans WHERE date >= ? AND date < ? ORDER BY date",
            (first.isoformat(), (first + timedelta(days=count)).isoformat()),
        ).fetchall()
        return pd.DataFrame([tuple(r) for r in rows], columns=FEEDS) if len(rows) == count else None

    # ---------------------------------------------------------------- results
    def put_forecast(self, row: dict):
        self._put("forecasts", row)

    def forecasts(self, issue_day: date | None = None) -> pd.DataFrame:
        where, args = ("WHERE issue_day = ?", (issue_day.isoformat(),)) if issue_day else ("", ())
        return pd.read_sql_query(
            f"SELECT * FROM forecasts {where} ORDER BY issue_day, horizon", self.db, params=args
        )

    def add_event(self, time: datetime, level: str, message: str):
        self.db.execute(
            "INSERT INTO events (time, level, message) VALUES (?, ?, ?)",
            (time.isoformat(), level, message),
        )

    def events(self, count: int = 50) -> list[dict]:
        rows = self.db.execute("SELECT time, level, message FROM events ORDER BY id DESC LIMIT ?", (count,))
        return [dict(r) for r in rows]
