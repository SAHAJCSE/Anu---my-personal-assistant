"""Persistent memory in a local SQLite file: facts, projects, tasks, reminders, chat log."""
from __future__ import annotations

from datetime import datetime
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),     # Anthropic
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),         # OpenAI / DeepSeek / generic sk-
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),        # Google API key
    re.compile(r"AQ\.[0-9A-Za-z_\-]{25,}"),        # Google Gemini AQ. key
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),           # Groq
    re.compile(r"gh[pous]_[A-Za-z0-9]{20,}"),      # GitHub classic tokens
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),   # GitHub fine-grained tokens
    re.compile(r"AKIA[0-9A-Z]{16}"),               # AWS access key
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),  # Slack tokens
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
    re.compile(r"(?i)\b(password|passwd|pwd|api[_ -]?key|secret|token|otp|pin|cvv)\b\s*(is|=|:)\s*\S+"),
    re.compile(r"\b\d{13,19}\b"),                  # card-like numbers
    re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b"),        # 12-digit government-ID-like numbers
]


class SecretRejected(ValueError):
    pass


def reject_secrets(text: str) -> None:
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            raise SecretRejected("looks like a secret/ID number - SKYDIVE never stores those")


def redact_secrets(text: str) -> str:
    """Replace any secret-like substring with [REDACTED] (safe for chat logs, errors, and captions)."""
    out = text or ""
    for pat in SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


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
CREATE TABLE IF NOT EXISTS activity_log(
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  user_msg TEXT NOT NULL,
  actions_json TEXT NOT NULL DEFAULT '[]',
  reply_msg TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'completed',
  provider TEXT NOT NULL DEFAULT '');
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
        if str(path) != ":memory:":
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute("PRAGMA synchronous=NORMAL")
                self.db.execute("PRAGMA busy_timeout=5000")
            except sqlite3.Error:
                pass
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        from .memory_engine import MemoryEngine
        self.engine = MemoryEngine(self.path, conn=self.db, lock=self._lock)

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
        cat = category.strip().lower() or "general"
        self._exec("INSERT OR IGNORE INTO facts(category, content, created) VALUES(?,?,?)",
                   (cat, content, time.time()))
        fid = self._rows("SELECT id FROM facts WHERE category=? AND content=?",
                         (cat, content))[0]["id"]
        if hasattr(self, "engine"):
            try:
                self.engine.save(content=content, category=cat, importance=0.8, confidence=0.9, source="manual")
            except (SecretRejected, ValueError):
                pass
        return fid

    def recall(self, query: str | None = None, category: str | None = None, limit: int = 20) -> list[dict]:
        if hasattr(self, "engine"):
            hits = self.engine.retrieve(query=query or "", limit=limit, category=category, update_access=False)
            if hits:
                return [{"id": h["id"], "category": h["category"], "content": h["content"]} for h in hits]
        sql, args, where = "SELECT id, category, content FROM facts", [], []
        if category:
            where.append("category=?"); args.append(category.lower())
        for tok in (query or "").split():
            where.append("(content LIKE ? OR category LIKE ?)"); args += [f"%{tok}%", f"%{tok}%"]
        if where:
            sql += " WHERE " + " AND ".join(where)
        return self._rows(sql + " ORDER BY id DESC LIMIT ?", tuple(args + [limit]))

    def forget(self, fact_id: int) -> bool:
        deleted_legacy = self._exec("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0
        deleted_mem = False
        if hasattr(self, "engine"):
            res = self.engine.delete(fact_id)
            deleted_mem = bool(res.get("ok") and res.get("verified"))
        return deleted_legacy or deleted_mem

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
        reject_secrets(title)
        if due:
            reject_secrets(due)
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
        reject_secrets(text)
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
        safe = redact_secrets(content[:4000])
        self._exec("INSERT INTO messages(ts, role, content) VALUES(?,?,?)", (time.time(), role, safe))

    def recent_messages(self, n: int = 6) -> list[dict]:
        return list(reversed(self._rows("SELECT role, content FROM messages ORDER BY id DESC LIMIT ?", (n,))))

    # ---- committed history log (user prompt + executed actions + reply)
    def log_activity(
        self,
        user_msg: str,
        actions: list[str] | None = None,
        reply_msg: str = "",
        status: str = "completed",
        provider: str = "",
    ) -> int:
        safe_user = redact_secrets((user_msg or "").strip()[:2000])
        safe_reply = redact_secrets((reply_msg or "").strip()[:4000])
        safe_actions = [redact_secrets(str(a).strip()[:200]) for a in (actions or []) if str(a).strip()]
        cur = self._exec(
            "INSERT INTO activity_log(ts, user_msg, actions_json, reply_msg, status, provider) VALUES(?,?,?,?,?,?)",
            (time.time(), safe_user, json.dumps(safe_actions), safe_reply, status or "completed", provider or ""),
        )
        return int(cur.lastrowid or 0)

    def history_entries(self, limit: int = 80) -> list[dict]:
        lim = max(1, min(300, int(limit)))
        act_rows = list(reversed(self._rows(
            "SELECT id, ts, user_msg, actions_json, reply_msg, status, provider FROM activity_log ORDER BY id DESC LIMIT ?",
            (lim,),
        )))
        entries: list[dict] = []
        earliest_act_ts = float(act_rows[0]["ts"]) if act_rows else float("inf")
        for r in act_rows:
            try:
                acts = json.loads(r.get("actions_json") or "[]")
                if not isinstance(acts, list):
                    acts = []
            except Exception:
                acts = []
            ts = float(r["ts"])
            entries.append({
                "id": r["id"],
                "ts": ts,
                "time_str": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                "user_msg": r["user_msg"],
                "actions": [str(a) for a in acts],
                "reply_msg": r["reply_msg"],
                "status": r.get("status") or "completed",
                "provider": r.get("provider") or "",
            })

        # Pair older legacy `messages` turns before the first activity_log record so prior history is browsable too.
        if len(entries) < lim:
            need = lim - len(entries)
            msg_rows = list(reversed(self._rows(
                "SELECT id, ts, role, content FROM messages WHERE ts < ? ORDER BY id DESC LIMIT ?",
                (earliest_act_ts, need * 2 + 4),
            )))
            legacy: list[dict] = []
            pending_user: dict | None = None
            for mr in msg_rows:
                role = (mr.get("role") or "").lower()
                ts = float(mr.get("ts") or 0)
                if role == "user":
                    if pending_user is not None:
                        legacy.append(pending_user)
                    pending_user = {
                        "id": f"m{mr['id']}",
                        "ts": ts,
                        "time_str": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                        "user_msg": mr.get("content") or "",
                        "actions": [],
                        "reply_msg": "",
                        "status": "committed",
                        "provider": "history",
                    }
                elif role == "assistant":
                    if pending_user is not None:
                        pending_user["reply_msg"] = mr.get("content") or ""
                        legacy.append(pending_user)
                        pending_user = None
                    else:
                        legacy.append({
                            "id": f"m{mr['id']}",
                            "ts": ts,
                            "time_str": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                            "user_msg": "(voice / session turn)",
                            "actions": [],
                            "reply_msg": mr.get("content") or "",
                            "status": "committed",
                            "provider": "history",
                        })
            if pending_user is not None:
                legacy.append(pending_user)
            entries = (legacy[-need:] if len(legacy) > need else legacy) + entries
        return entries[-lim:]

    # ---- meta
    def get_meta(self, key: str) -> str | None:
        r = self._rows("SELECT value FROM meta WHERE key=?", (key,))
        return r[0]["value"] if r else None

    def set_meta(self, key: str, value: str) -> None:
        self._exec("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (key, value))
