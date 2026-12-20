"""Persistent memory in a local SQLite file: facts, projects, tasks, reminders, chat log."""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path

SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"gh[pous]_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)\b(password|passwd|pwd|api[_ -]?key|secret|token|otp|pin|cvv)\b\s*(is|=|:)\s*\S+"),
    re.compile(r"\b\d{13,19}\b"),             # card-like numbers
    re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b"),   # 12-digit government-ID-like numbers
]


class SecretRejected(ValueError):
    pass


def reject_secrets(text: str) -> None:
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            raise SecretRejected("looks like a secret/ID number - SKYDIVE never stores those")


SCHEMA = """
CREATE TABLE IF NOT EXISTS facts(
  id INTEGER PRIMARY KEY, category TEXT NOT NULL, content TEXT NOT NULL,
  created REAL NOT NULL, UNIQUE(category, content));
CREATE TABLE IF NOT EXISTS projects(
  name TEXT PRIMARY KEY, kind TEXT DEFAULT 'project', status TEXT DEFAULT 'active',
  notes TEXT DEFAULT '', updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, due TEXT, done INTEGER DEFAULT 0, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reminders(
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, due_ts REAL NOT NULL, fired INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


class Memory:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    # ---- facts
    def remember(self, category: str, content: str) -> int:
        content = content.strip()
        if not content:
            raise ValueError("empty fact")
        reject_secrets(content)
        self._exec("INSERT OR IGNORE INTO facts(category, content, created) VALUES(?,?,?)",
                   (category.strip().lower() or "general", content, time.time()))
        return self._rows("SELECT id FROM facts WHERE category=? AND content=?",
                          (category.strip().lower() or "general", content))[0]["id"]

    def recall(self, query: str | None = None, category: str | None = None, limit: int = 20) -> list[dict]:
        sql, args, where = "SELECT id, category, content FROM facts", [], []
        if category:
            where.append("category=?"); args.append(category.lower())
        for tok in (query or "").split():
            where.append("(content LIKE ? OR category LIKE ?)"); args += [f"%{tok}%", f"%{tok}%"]
        if where:
            sql += " WHERE " + " AND ".join(where)
        return self._rows(sql + " ORDER BY id DESC LIMIT ?", tuple(args + [limit]))

    def forget(self, fact_id: int) -> bool:
        return self._exec("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0

    # ---- projects / learning goals
    def upsert_project(self, name: str, kind: str | None = None, status: str | None = None,
                       notes: str | None = None) -> None:
        if notes:
            reject_secrets(notes)
        cur = self._rows("SELECT * FROM projects WHERE lower(name)=lower(?)", (name,))
        now = time.time()
        if cur:
            old = cur[0]
            self._exec("UPDATE projects SET kind=?, status=?, notes=?, updated=? WHERE name=?",
                       (kind or old["kind"], status or old["status"],
                        notes if notes is not None else old["notes"], now, old["name"]))
        else:
            self._exec("INSERT INTO projects(name, kind, status, notes, updated) VALUES(?,?,?,?,?)",
                       (name, kind or "project", status or "active", notes or "", now))

    def list_projects(self, kind: str | None = None) -> list[dict]:
        if kind:
            return self._rows("SELECT * FROM projects WHERE kind=? ORDER BY updated DESC", (kind,))
        return self._rows("SELECT * FROM projects ORDER BY updated DESC")

    # ---- tasks
    def add_task(self, title: str, due: str | None = None) -> int:
        return self._exec("INSERT INTO tasks(title, due, created) VALUES(?,?,?)",
                          (title.strip(), due, time.time())).lastrowid

    def list_tasks(self, include_done: bool = False) -> list[dict]:
        sql = "SELECT id, title, due, done FROM tasks"
        if not include_done:
            sql += " WHERE done=0"
        return self._rows(sql + " ORDER BY (due IS NULL), due, id")

    def complete_task(self, task_id: int) -> bool:
        return self._exec("UPDATE tasks SET done=1 WHERE id=?", (task_id,)).rowcount > 0

    # ---- reminders
    def add_reminder(self, text: str, due_ts: float) -> int:
        return self._exec("INSERT INTO reminders(text, due_ts) VALUES(?,?)", (text.strip(), due_ts)).lastrowid

    def due_reminders(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        rows = self._rows("SELECT * FROM reminders WHERE fired=0 AND due_ts<=? ORDER BY due_ts", (now,))
        for r in rows:
            self._exec("UPDATE reminders SET fired=1 WHERE id=?", (r["id"],))
        return rows

    def upcoming_reminders(self, limit: int = 10) -> list[dict]:
        return self._rows("SELECT * FROM reminders WHERE fired=0 ORDER BY due_ts LIMIT ?", (limit,))

    # ---- chat log (short recap carried across sessions)
    def log_message(self, role: str, content: str) -> None:
        self._exec("INSERT INTO messages(ts, role, content) VALUES(?,?,?)", (time.time(), role, content[:4000]))

    def recent_messages(self, n: int = 6) -> list[dict]:
        return list(reversed(self._rows("SELECT role, content FROM messages ORDER BY id DESC LIMIT ?", (n,))))

    # ---- meta
    def get_meta(self, key: str) -> str | None:
        r = self._rows("SELECT value FROM meta WHERE key=?", (key,))
        return r[0]["value"] if r else None

    def set_meta(self, key: str, value: str) -> None:
        self._exec("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (key, value))
