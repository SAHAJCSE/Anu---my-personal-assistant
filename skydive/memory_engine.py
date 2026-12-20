"""Local-first, zero-cost ChatGPT-style Long-Term Memory Engine for Anu.

Stack (100% offline, zero paid APIs, zero cloud servers):
- SQLite 3 with WAL mode + FTS5 full-text search (Porter stemmer + unicode61)
- Hybrid ranking: FTS5 BM25 + token/char-ngram cosine similarity + importance + recency + confidence + project boost
- Optional lazy Sentence-Transformers backend (used ONLY if already installed & explicitly enabled; never auto-downloads)
- Automatic duplicate detection, subject-scoped updates/corrections, and conflict protection with full history
- Async bounded-queue extraction pipeline (never blocks mic, captions, GUI, or TTS)
- Validated JSON export/import + SQLite online backup/restore + corrupted-DB auto-recovery
"""
from __future__ import annotations

import collections
import json
import math
import queue
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .memory import SecretRejected, redact_secrets, reject_secrets

VALID_CATEGORIES = {
    "preference",
    "goal",
    "project",
    "learning",
    "decision",
    "workflow",
    "personal",
    "general",
}
VALID_RELATIONS = {"supersedes", "extends", "related_to", "corrects", "contradicts"}
MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMPORT_ROWS = 20_000
EXPORT_VERSION = 1

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "to", "of", "in", "on", "for",
    "with", "and", "or", "but", "at", "by", "from", "as", "it", "this", "that", "these", "those",
    "i", "me", "my", "mine", "you", "your", "he", "his", "we", "our", "do", "does", "did", "have",
    "has", "had", "will", "would", "can", "could", "should", "what", "how", "why", "when", "where",
    "who", "please", "anu", "hey", "hi", "hii", "hello", "oye", "yaar", "bhai", "karo", "kar", "do",
    "mera", "meri", "mere", "mujhe", "main", "mai", "hai", "hain", "tha", "thi", "ko", "ka", "ki",
    "ke", "se", "pe", "par", "bhi", "aur", "ya", "kya", "ho", "gaya", "gayi", "raha", "rahi", "hun",
    "continue", "open", "show", "tell", "about", "previous", "saved", "remember", "memory", "memories",
    "update", "forget", "prefer",
}

MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'general',
    content TEXT NOT NULL,
    normalized_key TEXT NOT NULL,
    subject_key TEXT NOT NULL DEFAULT '',
    importance REAL NOT NULL DEFAULT 0.6,
    confidence REAL NOT NULL DEFAULT 0.85,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_accessed_at REAL NOT NULL,
    access_count INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS memory_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id INTEGER NOT NULL,
    related_memory_id INTEGER NOT NULL,
    relation_type TEXT NOT NULL,
    created_at REAL NOT NULL,
    FOREIGN KEY(memory_id) REFERENCES memories(id) ON DELETE CASCADE,
    FOREIGN KEY(related_memory_id) REFERENCES memories(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS memory_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_active_cat ON memories(is_active, category);
CREATE INDEX IF NOT EXISTS idx_memories_subject ON memories(is_active, subject_key);
CREATE INDEX IF NOT EXISTS idx_memories_norm ON memories(is_active, normalized_key);
CREATE INDEX IF NOT EXISTS idx_memories_updated ON memories(is_active, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_rel_mem ON memory_relations(memory_id);
CREATE INDEX IF NOT EXISTS idx_rel_related ON memory_relations(related_memory_id);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content,
    category,
    subject_key,
    content='memories',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, category, subject_key)
    VALUES (new.id, new.content, new.category, new.subject_key);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, category, subject_key)
    VALUES ('delete', old.id, old.content, old.category, old.subject_key);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, category, subject_key)
    VALUES ('delete', old.id, old.content, old.category, old.subject_key);
    INSERT INTO memories_fts(rowid, content, category, subject_key)
    VALUES (new.id, new.content, new.category, new.subject_key);
END;
"""


def _norm_text(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip().lower())
    return s.strip(" .,!?;:")


def _keywords(text: str) -> list[str]:
    toks = re.findall(r"[a-zA-Z0-9][a-zA-Z0-9+#._-]*", (text or "").lower())
    return [t for t in toks if len(t) >= 2 and t not in _STOPWORDS]


def _char_ngrams(text: str, n: int = 3) -> collections.Counter:
    s = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
    if len(s) < n:
        return collections.Counter([s]) if s else collections.Counter()
    return collections.Counter(s[i : i + n] for i in range(len(s) - n + 1))


def _cosine_counter(a: collections.Counter, b: collections.Counter) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return (dot / (na * nb)) if (na and nb) else 0.0


def _jaccard_tokens(a: str, b: str) -> float:
    sa, sb = set(_keywords(a)), set(_keywords(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _clamp01(v: float, default: float = 0.6) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, x))


def _infer_category(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("prefer", "favorite", "favourite", "like ", "dislike", "pasand", "short explanation", "concise")):
        return "preference"
    if any(k in low for k in ("goal", "aim ", "want to become", "internship", "crack ", "placement")):
        return "goal"
    if any(k in low for k in ("learning", "studying", "completed", "finished", "collections", "dsa", "java", "python", "react", "sql", "prep", "preparation")):
        return "learning"
    if any(k in low for k in ("project", "building", "app", "dashboard", "website", "repo", "fintrack", "aitoolhub", "museumvault", "panel ai", "invoicepilot", "portfolio")):
        return "project"
    if any(k in low for k in ("decided", "decision", "switched to", "using ", "chose ")):
        return "decision"
    if any(k in low for k in ("workflow", "always open", "default browser", "routine", "habit")):
        return "workflow"
    return "general"


def _infer_subject_key(category: str, content: str) -> str:
    kws = _keywords(content)
    if not kws:
        return ""
    # Anchor common multi-update topics cleanly so "Java basics" -> "Java Collections" links!
    low = content.lower()
    for topic in (
        "java", "python", "dsa", "sql", "react", "javascript", "typescript", "system design",
        "fintrack", "aitoolhub", "museumvault", "panel ai", "invoicepilot", "portfolio",
        "explanation", "browser", "language", "voice", "theme", "internship",
    ):
        if topic in low:
            return f"{category}:{topic.replace(' ', '_')}"
    return f"{category}:{kws[0]}"


def _fts_query(query: str) -> str:
    """Build a safe FTS5 OR-prefix query string (never raises syntax error on punctuation)."""
    toks = _keywords(query)
    if not toks:
        raw = re.findall(r"[a-zA-Z0-9]+", (query or "").lower())
        toks = [t for t in raw if len(t) >= 2]
    if not toks:
        return ""
    safe = []
    for t in toks[:10]:
        cleaned = re.sub(r'[^a-zA-Z0-9]', '', t)
        if len(cleaned) >= 2:
            safe.append(f'"{cleaned}"*')
    return " OR ".join(safe)


# =====================================================================
# Optional Lazy Embedding Backend (NEVER downloads automatically!)
# =====================================================================
class _OptionalLocalEmbedder:
    """Uses sentence-transformers strictly from local cache if pre-installed & enabled."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        self.model_name = model_name
        self._model = None
        self._checked = False
        self._cache: collections.OrderedDict[str, list[float]] = collections.OrderedDict()

    @property
    def available(self) -> bool:
        if self._checked:
            return self._model is not None
        self._checked = True
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]
            self._model = SentenceTransformer(self.model_name, local_files_only=True)
        except Exception:
            self._model = None
        return self._model is not None

    def embed(self, text: str) -> list[float] | None:
        if not self.available or self._model is None:
            return None
        key = _norm_text(text)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        try:
            vec = self._model.encode(text, normalize_embeddings=True).tolist()
            self._cache[key] = vec
            if len(self._cache) > 512:
                self._cache.popitem(last=False)
            return vec
        except Exception:
            return None

    @staticmethod
    def cosine(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        return float(sum(x * y for x, y in zip(a, b)))


# =====================================================================
# Automatic Memory Extraction Pipeline (Zero-Cost, Offline, Heuristic)
# =====================================================================
_IGNORE_PATTERNS = [
    re.compile(r"\?\s*$"),  # questions
    re.compile(r"^(?:hi+|hey+|hello|yo|ok|okay|thanks?|thank you|bye|good morning|good night|hmm|yes|no|sure|nice|cool|great)\b[.!]*$", re.I),
    re.compile(r"^(?:set |increase |decrease |turn |enable |disable |mute|unmute|play |pause|resume|stop |open |close |minimize|maximize|refresh|reload|next |prev|previous |search |click |scroll )", re.I),
    re.compile(r"^(?:volume|brightness|wifi|wi-fi|bluetooth|dnd|do not disturb|tab)\b", re.I),
    re.compile(r"^(?:what|who|when|where|why|how|which|can you|could you|tell me|explain|show me)\b", re.I),
]

_EXTRACT_RULES: list[tuple[re.Pattern, str, float, float]] = [
    # (pattern, category, importance, confidence)
    (re.compile(r"\b(?:i prefer|i always prefer|i like to|my favorite|my favourite|mujhe .* pasand hai|i want (?:short|concise|brief|detailed) )\b", re.I), "preference", 0.85, 0.90),
    (re.compile(r"\b(?:my goal is|i want to become|i am aiming|i'm aiming|preparing for|i am preparing|i'm preparing|crack (?:placements|interviews|faang))\b", re.I), "goal", 0.90, 0.88),
    (re.compile(r"\b(?:i completed|i finished|i've completed|i've finished|i have completed|maine .* (?:complete|khatam|finish)|i am learning|i'm learning|currently learning|started learning)\b", re.I), "learning", 0.85, 0.88),
    (re.compile(r"\b(?:i am building|i'm building|working on (?:my |a )?project|my project|my ongoing project|building a |shipped )\b", re.I), "project", 0.85, 0.86),
    (re.compile(r"\b(?:i decided to|decided to use|switched from .* to|actually i (?:use|prefer|switched)|correction:)\b", re.I), "decision", 0.85, 0.92),
    (re.compile(r"\b(?:my workflow is|i always use|always open .* in|my default browser is)\b", re.I), "workflow", 0.78, 0.86),
    (re.compile(r"\b(?:i am a |i'm a |i study |my name is |i live in )\b", re.I), "personal", 0.75, 0.85),
]


def extract_candidate(user_text: str) -> dict[str, Any] | None:
    """Return a structured memory candidate dict if `user_text` contains durable info, else None."""
    txt = " ".join((user_text or "").strip().split())
    if len(txt) < 12 or len(txt.split()) < 3 or len(txt) > 500:
        return None
    for pat in _IGNORE_PATTERNS:
        if pat.search(txt):
            return None
    # Never extract secrets
    try:
        reject_secrets(txt)
    except SecretRejected:
        return None

    best_match = None
    for pat, cat, imp, conf in _EXTRACT_RULES:
        if pat.search(txt):
            if best_match is None or imp > best_match["importance"]:
                best_match = {
                    "category": cat,
                    "content": txt.rstrip("."),
                    "importance": imp,
                    "confidence": conf,
                    "is_correction": bool(re.search(r"\b(?:actually|switched from|correction:|instead of|now i)\b", txt, re.I)),
                }
    return best_match


# =====================================================================
# Memory Engine (SQLite + FTS5 + Hybrid Retrieval + Backup/Restore)
# =====================================================================
class MemoryEngine:
    """Thread-safe local-first long-term memory store with FTS5 hybrid search."""

    def __init__(self, db_path: str | Path, conn: sqlite3.Connection | None = None,
                 lock: threading.RLock | None = None, enable_embeddings: bool = False):
        self.db_path = Path(db_path) if str(db_path) != ":memory:" else Path(":memory:")
        self._owns_conn = conn is None
        self._lock = lock or threading.RLock()
        self.recovered_from_corruption = False
        self.corrupt_backup_path: Path | None = None
        self._cache: collections.OrderedDict[tuple, list[dict[str, Any]]] = collections.OrderedDict()
        self._embedder = _OptionalLocalEmbedder() if enable_embeddings else None
        self._bg_q: queue.Queue = queue.Queue(maxsize=64)
        self._bg_stop = threading.Event()
        self._bg_thread: threading.Thread | None = None

        if conn is not None:
            self.db = conn
            self._init_schema()
        else:
            self.db = self._open_with_recovery(self.db_path)
            self._init_schema()
        self._migrate_legacy_facts()

    def _open_with_recovery(self, path: Path) -> sqlite3.Connection:
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = None
            try:
                conn = sqlite3.connect(str(path), check_same_thread=False)
                conn.row_factory = sqlite3.Row
                ok = conn.execute("PRAGMA quick_check").fetchone()[0]
                if str(ok).lower() != "ok":
                    raise sqlite3.DatabaseError(f"integrity check failed: {ok}")
                try:
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA foreign_keys=ON")
                except sqlite3.Error:
                    pass
                return conn
            except sqlite3.DatabaseError:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                bak = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
                try:
                    shutil.copy2(path, bak)
                    self.corrupt_backup_path = bak
                except OSError:
                    pass
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
                self.recovered_from_corruption = True
                conn = sqlite3.connect(str(path), check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA foreign_keys=ON")
                return conn
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            self.db.executescript(MEMORY_SCHEMA)
            defaults = {
                "auto_memory": "1",
                "max_prompt_memories": "8",
                "semantic_backend": "tfidf_fts5",
            }
            for k, v in defaults.items():
                self.db.execute("INSERT OR IGNORE INTO memory_settings(key, value) VALUES(?, ?)", (k, v))
            self.db.commit()

    def _invalidate_cache(self) -> None:
        self._cache.clear()

    def _migrate_legacy_facts(self) -> None:
        """One-time non-destructive copy of legacy `facts` rows into `memories`."""
        with self._lock:
            done = self.db.execute("SELECT value FROM memory_settings WHERE key='migrated_legacy_facts'").fetchone()
            if done and done[0] == "1":
                return
            tbl = self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='facts'").fetchone()
            if tbl:
                rows = self.db.execute("SELECT category, content, created FROM facts").fetchall()
                for r in rows:
                    try:
                        cat = str(r["category"] or "general").lower()
                        if cat not in VALID_CATEGORIES:
                            cat = _infer_category(r["content"])
                        self.save(
                            content=r["content"],
                            category=cat,
                            importance=0.75,
                            confidence=0.85,
                            source="migrated",
                        )
                    except (SecretRejected, ValueError):
                        continue
            self.db.execute(
                "INSERT OR REPLACE INTO memory_settings(key, value) VALUES('migrated_legacy_facts', '1')"
            )
            self.db.commit()

    # ------------------------------------------------------------------ Settings
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock:
            r = self.db.execute("SELECT value FROM memory_settings WHERE key=?", (key,)).fetchone()
            return str(r[0]) if r else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO memory_settings(key, value) VALUES(?, ?)", (key, str(value)))
            self.db.commit()
            self._invalidate_cache()

    def is_auto_memory_enabled(self) -> bool:
        return self.get_setting("auto_memory", "1") == "1"

    def set_auto_memory(self, enabled: bool) -> None:
        self.set_setting("auto_memory", "1" if enabled else "0")

    # ------------------------------------------------------------------ Save / Update / Deduplicate
    def save(
        self,
        content: str,
        category: str = "",
        importance: float = 0.65,
        confidence: float = 0.85,
        source: str = "manual",
        subject_key: str = "",
        force_update: bool = False,
        is_correction: bool = False,
    ) -> dict[str, Any]:
        """Save a memory with secret protection, deduplication, and conflict-safe updates."""
        clean = " ".join((content or "").strip().split())
        if not clean:
            raise ValueError("empty memory content")
        if len(clean) > 2000:
            clean = clean[:2000]
        reject_secrets(clean)

        cat = (category or "").strip().lower()
        if not cat or cat not in VALID_CATEGORIES:
            cat = _infer_category(clean)
        imp = _clamp01(importance, 0.65)
        conf = _clamp01(confidence, 0.85)
        norm = _norm_text(clean)
        subj = (subject_key or _infer_subject_key(cat, clean)).strip().lower()
        now = time.time()

        with self._lock:
            # 1. Exact duplicate check
            dup = self.db.execute(
                "SELECT * FROM memories WHERE is_active=1 AND normalized_key=? LIMIT 1",
                (norm,),
            ).fetchone()
            if dup:
                new_imp = max(float(dup["importance"]), imp)
                new_conf = max(float(dup["confidence"]), conf)
                self.db.execute(
                    "UPDATE memories SET importance=?, confidence=?, updated_at=? WHERE id=?",
                    (new_imp, new_conf, now, dup["id"]),
                )
                self.db.commit()
                self._invalidate_cache()
                return {"ok": True, "id": int(dup["id"]), "status": "duplicate", "category": dup["category"]}

            # 2. Check existing active memories sharing subject_key for update/extension/conflict
            existing = None
            if subj:
                cand_rows = self.db.execute(
                    "SELECT * FROM memories WHERE is_active=1 AND subject_key=? ORDER BY updated_at DESC LIMIT 5",
                    (subj,),
                ).fetchall()
                for row in cand_rows:
                    sim = _jaccard_tokens(row["content"], clean)
                    if is_correction or force_update or sim >= 0.45:
                        existing = row
                        break

            # 3. Also check global near-duplicates via FTS5 when no subject match fired
            if existing is None:
                fq = _fts_query(clean)
                if fq:
                    try:
                        near_rows = self.db.execute(
                            """
                            SELECT m.* FROM memories_fts f
                            JOIN memories m ON m.id = f.rowid
                            WHERE memories_fts MATCH ? AND m.is_active=1
                            LIMIT 5
                            """,
                            (fq,),
                        ).fetchall()
                        for row in near_rows:
                            if row["category"] == cat and _jaccard_tokens(row["content"], clean) >= 0.68:
                                existing = row
                                break
                    except sqlite3.OperationalError:
                        pass

            # 4. Handle conflict / update vs fresh insert
            if existing is not None:
                old_id = int(existing["id"])
                old_conf = float(existing["confidence"])
                # Never silently overwrite a high-confidence memory with an uncertain guess!
                if not force_update and not is_correction and old_conf >= 0.80 and conf < 0.60:
                    cur = self.db.execute(
                        """
                        INSERT INTO memories(category, content, normalized_key, subject_key,
                                             importance, confidence, created_at, updated_at,
                                             last_accessed_at, access_count, source, is_active)
                        VALUES(?,?,?,?,?,?,?,?,?,0,?,1)
                        """,
                        (cat, clean, norm, subj, imp, conf, now, now, now, source),
                    )
                    new_id = int(cur.lastrowid)
                    self.db.execute(
                        "INSERT INTO memory_relations(memory_id, related_memory_id, relation_type, created_at) VALUES(?,?,?,?)",
                        (new_id, old_id, "contradicts", now),
                    )
                    self.db.commit()
                    self._invalidate_cache()
                    return {
                        "ok": True,
                        "id": new_id,
                        "status": "conflict_kept_both",
                        "related_id": old_id,
                        "category": cat,
                    }

                # Supersede / extend / correct existing memory while preserving history
                rel = "corrects" if is_correction else ("supersedes" if force_update else "extends")
                self.db.execute("UPDATE memories SET is_active=0, updated_at=? WHERE id=?", (now, old_id))
                cur = self.db.execute(
                    """
                    INSERT INTO memories(category, content, normalized_key, subject_key,
                                         importance, confidence, created_at, updated_at,
                                         last_accessed_at, access_count, source, is_active)
                    VALUES(?,?,?,?,?,?,?,?,?,0,?,1)
                    """,
                    (cat, clean, norm, subj, max(imp, float(existing["importance"])), conf, now, now, now, source),
                )
                new_id = int(cur.lastrowid)
                self.db.execute(
                    "INSERT INTO memory_relations(memory_id, related_memory_id, relation_type, created_at) VALUES(?,?,?,?)",
                    (new_id, old_id, rel, now),
                )
                self.db.commit()
                self._invalidate_cache()
                return {
                    "ok": True,
                    "id": new_id,
                    "status": "updated",
                    "replaced_id": old_id,
                    "relation": rel,
                    "category": cat,
                }

            # 5. Fresh insert
            cur = self.db.execute(
                """
                INSERT INTO memories(category, content, normalized_key, subject_key,
                                     importance, confidence, created_at, updated_at,
                                     last_accessed_at, access_count, source, is_active)
                VALUES(?,?,?,?,?,?,?,?,?,0,?,1)
                """,
                (cat, clean, norm, subj, imp, conf, now, now, now, source),
            )
            new_id = int(cur.lastrowid)
            self.db.commit()
            self._invalidate_cache()
            return {"ok": True, "id": new_id, "status": "created", "category": cat}

    def update(self, memory_id: int, new_content: str, category: str | None = None,
               importance: float | None = None, confidence: float | None = None) -> dict[str, Any]:
        """Explicitly update an existing memory by id (creates new version & preserves history)."""
        clean = " ".join((new_content or "").strip().split())
        if not clean:
            return {"ok": False, "error": "Empty content."}
        reject_secrets(clean)
        with self._lock:
            old = self.db.execute("SELECT * FROM memories WHERE id=? AND is_active=1", (int(memory_id),)).fetchone()
            if not old:
                return {"ok": False, "error": f"No active memory #{memory_id} found."}
            cat = (category or old["category"]).strip().lower()
            if cat not in VALID_CATEGORIES:
                cat = old["category"]
            imp = _clamp01(importance, float(old["importance"])) if importance is not None else float(old["importance"])
            conf = _clamp01(confidence, float(old["confidence"])) if confidence is not None else max(float(old["confidence"]), 0.9)
            now = time.time()
            self.db.execute("UPDATE memories SET is_active=0, updated_at=? WHERE id=?", (now, old["id"]))
            cur = self.db.execute(
                """
                INSERT INTO memories(category, content, normalized_key, subject_key,
                                     importance, confidence, created_at, updated_at,
                                     last_accessed_at, access_count, source, is_active)
                VALUES(?,?,?,?,?,?,?,?,?,0,?,1)
                """,
                (cat, clean, _norm_text(clean), old["subject_key"] or _infer_subject_key(cat, clean), imp, conf, now, now, now, "manual_update"),
            )
            new_id = int(cur.lastrowid)
            self.db.execute(
                "INSERT INTO memory_relations(memory_id, related_memory_id, relation_type, created_at) VALUES(?,?,?,?)",
                (new_id, int(old["id"]), "corrects", now),
            )
            self.db.commit()
            self._invalidate_cache()
            return {"ok": True, "id": new_id, "replaced_id": int(old["id"]), "category": cat, "content": clean}

    def delete(self, memory_id: int) -> dict[str, Any]:
        """Permanently delete a memory and verify deletion before reporting success."""
        mid = int(memory_id)
        with self._lock:
            cur = self.db.execute("DELETE FROM memories WHERE id=?", (mid,))
            self.db.execute("DELETE FROM memory_relations WHERE memory_id=? OR related_memory_id=?", (mid, mid))
            self.db.commit()
            self._invalidate_cache()
            still = self.db.execute("SELECT COUNT(*) FROM memories WHERE id=?", (mid,)).fetchone()[0]
            if cur.rowcount == 0:
                return {"ok": False, "error": f"No memory #{mid} found."}
            if still != 0:
                return {"ok": False, "error": f"Failed to verify deletion of memory #{mid}."}
            return {"ok": True, "deleted_id": mid, "verified": True}

    def clear_all(self, confirmed: bool = False) -> dict[str, Any]:
        """Clear all memories ONLY after explicit confirmation."""
        if not confirmed:
            return {"ok": False, "error": "Explicit confirmation required (confirmed=True) to clear all memories."}
        with self._lock:
            count = self.db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            self.db.execute("DELETE FROM memory_relations")
            self.db.execute("DELETE FROM memories")
            self.db.commit()
            self._invalidate_cache()
            remaining = self.db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            return {"ok": remaining == 0, "deleted_count": int(count), "remaining": int(remaining)}

    # ------------------------------------------------------------------ Hybrid Retrieval
    def retrieve(
        self,
        query: str,
        limit: int | None = None,
        category: str | None = None,
        update_access: bool = True,
    ) -> list[dict[str, Any]]:
        """Retrieve top-K relevant memories using FTS5 + char-ngram similarity + recency + importance."""
        max_k = int(limit if limit is not None else self.get_setting("max_prompt_memories", "8"))
        max_k = max(1, min(30, max_k))
        cat_filter = (category or "").strip().lower() or None
        q_clean = " ".join((query or "").strip().split())
        cache_key = (q_clean.lower(), max_k, cat_filter)

        with self._lock:
            if not update_access and cache_key in self._cache:
                self._cache.move_to_end(cache_key)
                return [dict(x) for x in self._cache[cache_key]]

            candidates: dict[int, tuple[sqlite3.Row, float]] = {}

            # 1. Indexed FTS5 match (fast even on 10,000+ rows)
            fq = _fts_query(q_clean)
            if fq:
                sql = """
                    SELECT m.*, bm25(memories_fts) AS rank_score
                    FROM memories_fts f
                    JOIN memories m ON m.id = f.rowid
                    WHERE memories_fts MATCH ? AND m.is_active=1
                """
                args: list[Any] = [fq]
                if cat_filter:
                    sql += " AND m.category=?"
                    args.append(cat_filter)
                sql += " ORDER BY rank_score LIMIT ?"
                args.append(max(25, max_k * 4))
                try:
                    for r in self.db.execute(sql, tuple(args)).fetchall():
                        # FTS5 bm25 is lower-is-better (negative); squash into (0, 1]
                        bm = max(0.0, min(1.0, 1.0 / (1.0 + math.exp(float(r["rank_score"]) * 0.45))))
                        candidates[int(r["id"])] = (r, bm)
                except sqlite3.OperationalError:
                    pass

            # 2. Fallback / supplement: recent important active memories (bounded scan <= 60 rows!)
            sup_sql = "SELECT * FROM memories WHERE is_active=1"
            sup_args: list[Any] = []
            if cat_filter:
                sup_sql += " AND category=?"
                sup_args.append(cat_filter)
            sup_sql += " ORDER BY importance DESC, updated_at DESC LIMIT 60"
            for r in self.db.execute(sup_sql, tuple(sup_args)).fetchall():
                candidates.setdefault(int(r["id"]), (r, 0.0))

            if not candidates:
                return []

            q_ng = _char_ngrams(q_clean)
            q_kws = set(_keywords(q_clean))
            q_emb = self._embedder.embed(q_clean) if (self._embedder and q_clean) else None
            now = time.time()

            scored: list[tuple[float, dict[str, Any]]] = []
            for mid, (row, bm_score) in candidates.items():
                content = row["content"]
                # Lexical / char-ngram similarity (handles Hinglish & partial words)
                ng_sim = _cosine_counter(q_ng, _char_ngrams(content)) if q_clean else 0.0
                tok_overlap = (len(q_kws & set(_keywords(content))) / max(1, len(q_kws))) if q_kws else 0.0
                emb_sim = 0.0
                if q_emb is not None and self._embedder is not None:
                    c_emb = self._embedder.embed(content)
                    if c_emb is not None:
                        emb_sim = max(0.0, self._embedder.cosine(q_emb, c_emb))

                sim = max(bm_score * 0.6 + tok_overlap * 0.4, ng_sim * 0.85, emb_sim)
                age_days = max(0.0, (now - float(row["updated_at"])) / 86400.0)
                recency = math.exp(-age_days / 30.0)
                imp = float(row["importance"])
                conf = float(row["confidence"])
                proj_boost = 1.0 if (row["category"] in ("project", "learning") and tok_overlap > 0) else 0.0

                if q_clean:
                    score = (0.48 * sim) + (0.22 * imp) + (0.14 * recency) + (0.10 * conf) + (0.06 * proj_boost)
                    # Skip unrelated zero-overlap items when query has specific keywords unless few hits
                    if sim < 0.08 and len(scored) >= max_k:
                        continue
                else:
                    score = (0.45 * imp) + (0.35 * recency) + (0.20 * conf)

                item = dict(row)
                item["score"] = round(score, 4)
                item["similarity"] = round(sim, 4)
                scored.append((score, item))

            scored.sort(key=lambda x: x[0], reverse=True)
            top = [it for _, it in scored[:max_k]]

            if update_access and top:
                ids = [it["id"] for it in top]
                placeholders = ",".join("?" for _ in ids)
                self.db.execute(
                    f"UPDATE memories SET last_accessed_at=?, access_count=access_count+1 WHERE id IN ({placeholders})",
                    tuple([now] + ids),
                )
                self.db.commit()

            self._cache[cache_key] = [dict(x) for x in top]
            if len(self._cache) > 64:
                self._cache.popitem(last=False)
            return top

    def search(self, query: str, category: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        return self.retrieve(query=query, limit=limit, category=category, update_access=False)

    def list_active(self, category: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM memories WHERE is_active=1"
            args: list[Any] = []
            if category:
                sql += " AND category=?"
                args.append(category.lower())
            sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
            args.append(max(1, min(500, int(limit))))
            return [dict(r) for r in self.db.execute(sql, tuple(args)).fetchall()]

    def categories(self) -> dict[str, int]:
        with self._lock:
            rows = self.db.execute(
                "SELECT category, COUNT(*) AS cnt FROM memories WHERE is_active=1 GROUP BY category ORDER BY cnt DESC"
            ).fetchall()
            return {str(r["category"]): int(r["cnt"]) for r in rows}

    def history(self, memory_id: int | None = None, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            if memory_id is None:
                rows = self.db.execute(
                    "SELECT * FROM memories ORDER BY updated_at DESC LIMIT ?", (max(1, min(200, int(limit))),)
                ).fetchall()
                return [dict(r) for r in rows]
            mid = int(memory_id)
            chain: list[dict[str, Any]] = []
            seen: set[int] = set()
            stack = [mid]
            while stack and len(chain) < limit:
                cur_id = stack.pop(0)
                if cur_id in seen:
                    continue
                seen.add(cur_id)
                r = self.db.execute("SELECT * FROM memories WHERE id=?", (cur_id,)).fetchone()
                if r:
                    d = dict(r)
                    rels = self.db.execute(
                        "SELECT related_memory_id, relation_type FROM memory_relations WHERE memory_id=?", (cur_id,)
                    ).fetchall()
                    d["relations"] = [dict(x) for x in rels]
                    chain.append(d)
                    for rel in rels:
                        stack.append(int(rel["related_memory_id"]))
            return chain

    # ------------------------------------------------------------------ JSON Export / Validated Import
    def export_json(self, path: str | Path) -> dict[str, Any]:
        out_path = Path(path)
        with self._lock:
            mems = [dict(r) for r in self.db.execute("SELECT * FROM memories ORDER BY id").fetchall()]
            rels = [dict(r) for r in self.db.execute("SELECT * FROM memory_relations ORDER BY id").fetchall()]
            sets = {
                str(r["key"]): str(r["value"])
                for r in self.db.execute("SELECT key, value FROM memory_settings").fetchall()
            }
        payload = {
            "version": EXPORT_VERSION,
            "exported_at": time.time(),
            "memories": mems,
            "relations": rels,
            "settings": sets,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(out_path.suffix + ".tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(out_path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return {"ok": True, "path": str(out_path), "exported_count": len(mems)}

    def import_json(self, path: str | Path) -> dict[str, Any]:
        src = Path(path)
        if not src.exists() or not src.is_file():
            return {"ok": False, "error": "Import file does not exist."}
        if src.stat().st_size > MAX_IMPORT_BYTES:
            return {"ok": False, "error": "Import file exceeds 10 MB safety limit."}
        try:
            data = json.loads(src.read_text(encoding="utf-8"))
        except Exception as e:
            return {"ok": False, "error": f"Invalid JSON: {e}"}
        if not isinstance(data, dict) or data.get("version") != EXPORT_VERSION:
            return {"ok": False, "error": "Unsupported or invalid memory export format (expected version=1)."}
        mems = data.get("memories")
        if not isinstance(mems, list) or len(mems) > MAX_IMPORT_ROWS:
            return {"ok": False, "error": "Invalid 'memories' list in import file."}

        imported = skipped_dup = skipped_bad = 0
        for row in mems:
            if not isinstance(row, dict):
                skipped_bad += 1
                continue
            if int(row.get("is_active", 1)) == 0:
                continue
            content = row.get("content")
            if not isinstance(content, str) or not content.strip():
                skipped_bad += 1
                continue
            cat = str(row.get("category") or "general").lower()
            if cat not in VALID_CATEGORIES:
                cat = "general"
            try:
                res = self.save(
                    content=content,
                    category=cat,
                    importance=_clamp01(row.get("importance", 0.65), 0.65),
                    confidence=_clamp01(row.get("confidence", 0.85), 0.85),
                    source="import",
                    subject_key=str(row.get("subject_key") or ""),
                )
                if res["status"] == "duplicate":
                    skipped_dup += 1
                else:
                    imported += 1
            except (SecretRejected, ValueError):
                skipped_bad += 1
        return {
            "ok": True,
            "imported": imported,
            "skipped_duplicates": skipped_dup,
            "skipped_invalid_or_secret": skipped_bad,
        }

    # ------------------------------------------------------------------ SQLite Online Backup / Restore
    def backup_db(self, dst_path: str | Path) -> dict[str, Any]:
        dst = Path(dst_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            target = sqlite3.connect(str(dst))
            try:
                self.db.backup(target)
                ok = target.execute("PRAGMA quick_check").fetchone()[0]
            finally:
                target.close()
        return {"ok": str(ok).lower() == "ok", "path": str(dst)}

    def restore_db(self, src_path: str | Path) -> dict[str, Any]:
        src = Path(src_path)
        if not src.exists() or not src.is_file():
            return {"ok": False, "error": "Backup file not found."}
        try:
            check_conn = sqlite3.connect(str(src))
            try:
                ok = check_conn.execute("PRAGMA quick_check").fetchone()[0]
                if str(ok).lower() != "ok":
                    return {"ok": False, "error": f"Backup integrity check failed: {ok}"}
                with self._lock:
                    check_conn.backup(self.db)
                    self._invalidate_cache()
            finally:
                check_conn.close()
            self._init_schema()
            return {"ok": True, "restored_from": str(src)}
        except sqlite3.DatabaseError as e:
            return {"ok": False, "error": f"Invalid SQLite backup: {e}"}

    # ------------------------------------------------------------------ Async Extraction Pipeline
    def _ensure_bg_worker(self) -> None:
        if self._bg_thread is not None and self._bg_thread.is_alive():
            return
        self._bg_stop.clear()
        self._bg_thread = threading.Thread(target=self._bg_worker, daemon=True, name="anu-mem-extract")
        self._bg_thread.start()

    def _bg_worker(self) -> None:
        while not self._bg_stop.is_set():
            try:
                text, source = self._bg_q.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                self.extract_and_save(text, source=source)
            except Exception:
                pass
            finally:
                self._bg_q.task_done()

    def extract_and_save(self, user_text: str, source: str = "auto") -> dict[str, Any] | None:
        if not self.is_auto_memory_enabled():
            return None
        cand = extract_candidate(user_text)
        if cand is None:
            return None
        try:
            return self.save(
                content=cand["content"],
                category=cand["category"],
                importance=cand["importance"],
                confidence=cand["confidence"],
                source=source,
                is_correction=cand.get("is_correction", False),
            )
        except (SecretRejected, ValueError):
            return None

    def extract_async(self, user_text: str, source: str = "auto") -> None:
        """Queue automatic memory extraction without blocking voice, captions, GUI, or TTS."""
        if not self.is_auto_memory_enabled():
            return
        self._ensure_bg_worker()
        try:
            self._bg_q.put_nowait((user_text, source))
        except queue.Full:
            pass  # drop silently under pressure — never block caller

    def flush_async(self, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while not self._bg_q.empty() and time.monotonic() < deadline:
            time.sleep(0.02)

    def stop(self) -> None:
        self._bg_stop.set()
        if self._owns_conn:
            with self._lock:
                try:
                    self.db.close()
                except Exception:
                    pass

    def format_prompt_context(self, query: str, limit: int | None = None) -> str:
        """Format ONLY relevant top-K memories safely for injection into LLM system prompt."""
        rows = self.retrieve(query=query, limit=limit, update_access=True)
        if not rows:
            return ""
        lines = []
        for r in rows:
            safe_txt = redact_secrets(str(r["content"]).replace("\r", " ").replace("\n", " "))
            lines.append(f"- [#{r['id']} {r['category']} conf={r['confidence']:.2f}] {safe_txt}")
        return "\n".join(lines)
