"""SQLite 存储：PID 参数方案、标定记录、称重历史、报告索引。"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from . import paths

_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, name TEXT NOT NULL,
  created REAL NOT NULL, simulated INTEGER NOT NULL DEFAULT 0, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_docs ON docs(kind, created);
CREATE TABLE IF NOT EXISTS weigh(
  t REAL NOT NULL, session TEXT NOT NULL, raw REAL, weight REAL, simulated INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_weigh ON weigh(session, t);
"""


class Database:
    def __init__(self, path: Path | str | None = None):
        self.path = str(path or paths.data_dir() / "electronstudio.db")
        self._lock = threading.RLock()
        self._c = sqlite3.connect(self.path, check_same_thread=False)
        self._c.executescript(_SCHEMA)

    def save(self, kind: str, name: str, body: Any, simulated: bool = False) -> int:
        with self._lock, self._c:
            cur = self._c.execute(
                "INSERT INTO docs(kind,name,created,simulated,body) VALUES(?,?,?,?,?)",
                (kind, name, time.time(), int(simulated), json.dumps(body, ensure_ascii=False)))
            return int(cur.lastrowid)

    def list(self, kind: str) -> list[dict]:
        with self._lock:
            rows = self._c.execute(
                "SELECT id,name,created,simulated,body FROM docs WHERE kind=? ORDER BY created DESC", (kind,)).fetchall()
        return [dict(id=r[0], name=r[1], created=r[2], simulated=bool(r[3]), body=json.loads(r[4])) for r in rows]

    def delete(self, doc_id: int) -> None:
        with self._lock, self._c:
            self._c.execute("DELETE FROM docs WHERE id=?", (doc_id,))

    def add_weights(self, rows: list[tuple]) -> None:
        """rows: (t, session, raw, weight, simulated)"""
        with self._lock, self._c:
            self._c.executemany("INSERT INTO weigh VALUES(?,?,?,?,?)", rows)

    def weights(self, session: str | None = None, limit: int = 100000) -> list[tuple]:
        q = "SELECT t,session,raw,weight,simulated FROM weigh"
        a: tuple = ()
        if session:
            q, a = q + " WHERE session=?", (session,)
        with self._lock:
            return self._c.execute(q + " ORDER BY t LIMIT ?", a + (limit,)).fetchall()

    def weight_sessions(self) -> list[tuple]:
        with self._lock:
            return self._c.execute(
                "SELECT session,MIN(t),COUNT(*),MAX(simulated) FROM weigh GROUP BY session ORDER BY 2 DESC").fetchall()

    def close(self) -> None:
        with self._lock:
            self._c.close()


_inst: Database | None = None


def db() -> Database:
    global _inst
    if _inst is None:
        _inst = Database()
    return _inst
