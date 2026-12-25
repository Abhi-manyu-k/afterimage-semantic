"""Open connections to one database, lent to whoever is reading or writing and taken back when they are done.

Opening one takes longer than most questions asked of it, so a few are kept. Nobody owns one: a thread that ends leaves
nothing open behind it, and closing never touches one that somebody is still writing with."""

from __future__ import annotations

import sqlite3
import threading
import weakref
from contextlib import contextmanager
from typing import Callable, Iterator

KEEP = 4  # how many wait to be used again. More than this at once is rare, and the rest are simply closed.


def _put_away(idle: list[sqlite3.Connection]) -> None:
    while idle:
        idle.pop().close()


class Lent:
    def __init__(self, connect: Callable[[], sqlite3.Connection]):
        self._connect = connect  # must be usable from any thread
        self._idle: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._mine = threading.local()
        self._closed = False
        weakref.finalize(self, _put_away, self._idle)

    @contextmanager
    def __call__(self) -> Iterator[sqlite3.Connection]:
        """A connection for this thread alone. Asked for again before it is given back, it is the same one, so that what is
        half written can be read by whoever is writing it."""
        held: sqlite3.Connection | None = getattr(self._mine, "conn", None)
        if held is not None:
            yield held
            return
        with self._lock:
            conn = self._idle.pop() if self._idle else None
        if conn is None:
            conn = self._connect()
        self._mine.conn = conn
        try:
            yield conn
        finally:
            self._mine.conn = None
            self._back(conn)

    def _back(self, conn: sqlite3.Connection) -> None:
        if not conn.in_transaction:  # one with something unfinished in it is never handed on
            with self._lock:
                if not self._closed and len(self._idle) < KEEP:
                    self._idle.append(conn)
                    return
        conn.close()

    def shrink(self) -> None:
        """Those waiting forget what they remember of the pages they read."""
        with self._lock:
            for conn in self._idle:
                try:
                    conn.execute("PRAGMA shrink_memory")
                except sqlite3.Error:
                    pass

    def close(self) -> None:
        """Those waiting are closed now, and those in use when they come back. Whoever still asks gets one of their own."""
        with self._lock:
            self._closed = True
            _put_away(self._idle)


__all__ = ["Lent"]
