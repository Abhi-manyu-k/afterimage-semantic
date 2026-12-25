"""Daily pages: one page per morning, stored apart from every book project.

The journal lives in its own SQLite file so that private morning writing never
enters a manuscript's search index, exports, or perspective checks.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import weakref
from contextlib import contextmanager
from datetime import date as Date
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DEFAULT_LLM_ENDPOINT, get_data_dir
from .kept import Kept

SNAPSHOT_MINUTES = 5
LARGE_CUT_CHARS = 200
BACKUPS_KEPT = 14

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS days (
    date TEXT PRIMARY KEY,
    body TEXT NOT NULL DEFAULT '',
    kept_line TEXT NOT NULL DEFAULT '',
    words INTEGER NOT NULL DEFAULT 0,
    risen INTEGER NOT NULL DEFAULT 0,
    light REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS day_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
    content TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_date ON day_snapshots(date, id);
CREATE INDEX IF NOT EXISTS idx_messages_scope ON messages(scope, id);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "goal": 250,
    "light": "sunrise",  # sunrise | day | night
    "horizon": "city",  # city | hills | plain
    "face": "serif",  # serif | sans | mono
    "size": 21,
    "llm_enabled": False,
    "llm_endpoint": DEFAULT_LLM_ENDPOINT,
    "llm_model": "",
    "llm_with_app": True,  # wake the model when it is asked for, and let it rest with the app
    "lookups": "ask",  # ask | off: whether words may go to Wikipedia, each time with a click
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def parse_day(value: str) -> Date:
    if not _DATE_RE.match(value or ""):
        raise ValueError("Dates must look like 2026-01-31.")
    return Date.fromisoformat(value)


def count_words(text: str) -> int:
    return len((text or "").split())


def _close_conns(conns: set[sqlite3.Connection], lock: threading.Lock) -> None:
    with lock:
        items = list(conns)
        conns.clear()
    for conn in items:
        try:
            conn.close()
        except sqlite3.Error:
            pass


class Journal:
    def __init__(self, data_dir: Path | str | None = None, small_mem: bool | None = None):
        from . import keeper

        self.data_dir = get_data_dir(data_dir)
        self.path = self.data_dir / "journal.sqlite3"
        self._small_mem = keeper.small() if small_mem is None else bool(small_mem)
        self._local = threading.local()
        self._conns: set[sqlite3.Connection] = set()
        self._conns_lock = threading.Lock()
        self._finalizer = weakref.finalize(self, _close_conns, self._conns, self._conns_lock)
        self.kept = Kept(self._open_watch)
        with self._open() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA_SQL)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _open_watch(self) -> sqlite3.Connection:
        """Dedicated non-writing connection so PRAGMA data_version sees every commit."""
        conn = sqlite3.connect(str(self.path), timeout=15.0, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        if self._small_mem:
            conn.execute("PRAGMA cache_size=-2048")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA mmap_size=8388608")
        else:
            conn.execute("PRAGMA cache_size=-8192")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA mmap_size=67108864")
        return conn

    def _conn(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            with self._conns_lock:
                if conn in self._conns:
                    return conn
        conn = self._connect()
        with self._conns_lock:
            self._conns.add(conn)
        self._local.conn = conn
        return conn

    def shrink_memory(self) -> None:
        """Ask SQLite to release idle page-cache memory on the current thread's connection."""
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.execute("PRAGMA shrink_memory")
            except sqlite3.Error:
                pass

    def close(self) -> None:
        self.kept.close()
        self._local.conn = None
        _close_conns(self._conns, self._conns_lock)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        yield self._conn()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        conn = self._conn()
        if conn.in_transaction:
            depth = getattr(self._local, "sp_depth", 0) + 1
            self._local.sp_depth = depth
            sp = f"j_sp_{depth}"
            conn.execute(f"SAVEPOINT {sp}")
            try:
                yield conn
            except BaseException:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                conn.execute(f"RELEASE SAVEPOINT {sp}")
                raise
            else:
                conn.execute(f"RELEASE SAVEPOINT {sp}")
            finally:
                self._local.sp_depth = depth - 1
            return
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")

    # Settings -----------------------------------------------------------

    def _load_settings_rows(self) -> dict[str, Any]:
        with self._open() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def settings(self) -> dict[str, Any]:
        raw = self.kept("settings", self._load_settings_rows)
        return {**DEFAULT_SETTINGS, **raw}

    def has_setting(self, key: str) -> bool:
        raw = self.kept("settings", self._load_settings_rows)
        return key in raw

    def update_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        with self._write() as conn:
            for key, value in values.items():
                if key in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT INTO settings(key, value_json) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                        (key, json.dumps(value)),
                    )
        return self.settings()

    # Days ---------------------------------------------------------------

    def get_day(self, day: str) -> dict[str, Any]:
        parse_day(day)
        with self._open() as conn:
            row = conn.execute("SELECT * FROM days WHERE date=?", (day,)).fetchone()
        if row is None:
            return {"date": day, "body": "", "kept_line": "", "words": 0, "risen": False, "light": 0.0, "updated_at": None}
        return self._day(row)

    @staticmethod
    def _day(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        out["risen"] = bool(out["risen"])
        return out

    def save_day(
        self,
        day: str,
        body: str | None = None,
        kept_line: str | None = None,
        risen: bool | None = None,
    ) -> dict[str, Any]:
        """Save a page verbatim. Earlier wording is snapshotted as the page changes."""
        parse_day(day)
        now = _now()
        goal = max(1, int(self.settings()["goal"]))
        with self._write() as conn:
            row = conn.execute("SELECT * FROM days WHERE date=?", (day,)).fetchone()
            if row is None:
                if not (body or "").strip() and not kept_line and not risen:
                    # Opening a blank page is not writing one.
                    return {**self.get_day(day)}
                conn.execute("INSERT INTO days(date, created_at, updated_at) VALUES (?, ?, ?)", (day, now, now))
                row = conn.execute("SELECT * FROM days WHERE date=?", (day,)).fetchone()
            old = row["body"]
            new = old if body is None else body
            if old.strip() and new != old and self._needs_snapshot(conn, day, old, new):
                conn.execute("INSERT INTO day_snapshots(date, body, created_at) VALUES (?, ?, ?)", (day, old, now))
            words = count_words(new)
            is_risen = bool(row["risen"]) or bool(risen) or words >= goal
            light = 1.0 if is_risen else max(0.0, min(1.0, words / goal))
            conn.execute(
                "UPDATE days SET body=?, kept_line=?, words=?, risen=?, light=?, updated_at=? WHERE date=?",
                (new, row["kept_line"] if kept_line is None else kept_line.strip(), words, int(is_risen), light, now, day),
            )
            row = conn.execute("SELECT * FROM days WHERE date=?", (day,)).fetchone()
        return self._day(row)

    @staticmethod
    def _needs_snapshot(conn: sqlite3.Connection, day: str, old: str, new: str) -> bool:
        if len(old) - len(new) >= LARGE_CUT_CHARS:
            return True
        last = conn.execute(
            "SELECT created_at FROM day_snapshots WHERE date=? ORDER BY id DESC LIMIT 1", (day,)
        ).fetchone()
        if last is None:
            return True
        age = datetime.now(timezone.utc) - datetime.fromisoformat(last["created_at"])
        return age.total_seconds() >= SNAPSHOT_MINUTES * 60

    def snapshots(self, day: str) -> list[dict[str, Any]]:
        parse_day(day)
        with self._open() as conn:
            rows = conn.execute("SELECT * FROM day_snapshots WHERE date=? ORDER BY id DESC", (day,)).fetchall()
        return [{**dict(r), "words": count_words(r["body"])} for r in rows]

    def list_days(self) -> list[dict[str, Any]]:
        """Every page that holds writing, oldest first."""
        return list(self.kept("days", self._list_days))

    def _list_days(self) -> list[dict[str, Any]]:
        with self._open() as conn:
            rows = conn.execute("SELECT * FROM days WHERE TRIM(body) != '' ORDER BY date ASC").fetchall()
        return [self._day(r) for r in rows]

    def search(self, query: str, limit: int = 30) -> list[dict[str, Any]]:
        needle = " ".join((query or "").split()).casefold()
        if not needle:
            return []
        out = []
        for day in reversed(self.list_days()):
            flat = " ".join(day["body"].split())
            at = flat.casefold().find(needle)
            if at < 0:
                continue
            start = max(0, at - 60)
            end = min(len(flat), at + len(needle) + 90)
            out.append(
                {
                    "date": day["date"],
                    "excerpt": ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else ""),
                }
            )
            if len(out) >= limit:
                break
        return out

    def export_markdown(self) -> str:
        parts = ["# Morning pages", ""]
        for day in self.list_days():
            parts += [f"## {day['date']}", ""]
            if day["kept_line"]:
                parts += [f"> {day['kept_line']}", ""]
            parts += [day["body"], ""]
        return "\n".join(parts)

    # Conversation -------------------------------------------------------

    def messages(self, scope: str, limit: int = 60) -> list[dict[str, Any]]:
        with self._open() as conn:
            rows = conn.execute(
                "SELECT * FROM (SELECT * FROM messages WHERE scope=? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (scope, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_message(self, scope: str, role: str, content: str, model: str = "") -> None:
        with self._write() as conn:
            conn.execute(
                "INSERT INTO messages(scope, role, content, model, created_at) VALUES (?, ?, ?, ?, ?)",
                (scope, role, content, model, _now()),
            )

    def clear_messages(self, scope: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM messages WHERE scope=?", (scope,))

    # Safety copies ------------------------------------------------------

    def daily_backup(self) -> Path | None:
        """Keep one copy per calendar day for the last two weeks of use."""
        if not self.list_days():
            return None
        folder = self.data_dir / "backups"
        dest = folder / f"journal_{Date.today().isoformat()}.sqlite3"
        if dest.exists():
            return dest
        partial = dest.with_suffix(".partial")
        partial.unlink(missing_ok=True)
        with self._open() as conn:
            target = sqlite3.connect(str(partial))
            try:
                conn.backup(target)
            finally:
                target.close()
        os.chmod(partial, 0o600)
        partial.replace(dest)
        for stale in sorted(folder.glob("journal_????-??-??.sqlite3"))[:-BACKUPS_KEPT]:
            stale.unlink()
        return dest
