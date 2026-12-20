"""Comprehensive tests for Anu's local-first Long-Term Memory Engine (18+ required scenarios)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from skydive.command_router import CommandParser
from skydive.memory import Memory, SecretRejected
from skydive.memory_engine import MemoryEngine, extract_candidate


# 1. Save a memory
def test_01_save_memory():
    eng = MemoryEngine(":memory:")
    r = eng.save("User prefers short, concise explanations", category="preference", importance=0.85, confidence=0.92)
    assert r["ok"] is True and r["status"] == "created"
    assert r["category"] == "preference"
    rows = eng.list_active()
    assert len(rows) == 1 and "short, concise" in rows[0]["content"]


# 2. Retrieve a memory
def test_02_retrieve_memory_java_and_project():
    eng = MemoryEngine(":memory:")
    eng.save("User completed Java Collections and is moving to Multithreading", category="learning", importance=0.85)
    eng.save("Ongoing project FinTrack AI is a personal finance coach built with React and Vite", category="project", importance=0.9)
    eng.save("User prefers dark blue text on white frosted glass UI", category="preference", importance=0.7)

    java_hits = eng.retrieve("Continue my Java preparation", limit=2)
    assert java_hits and "Java Collections" in java_hits[0]["content"]

    proj_hits = eng.retrieve("Open my FinTrack project", limit=2)
    assert proj_hits and "FinTrack" in proj_hits[0]["content"]

    pref_hits = eng.retrieve("What was my UI preference?", limit=2)
    assert pref_hits and "frosted glass" in pref_hits[0]["content"]


# 3. Update an existing memory (preserves history & relations)
def test_03_update_existing_memory_preserves_history():
    eng = MemoryEngine(":memory:")
    r1 = eng.save("User is learning Java basics", category="learning", importance=0.7, confidence=0.85)
    r2 = eng.save("User has completed Java Collections", category="learning", importance=0.85, confidence=0.9, is_correction=True)
    assert r2["status"] == "updated"
    assert r2["replaced_id"] == r1["id"]

    active = eng.list_active(category="learning")
    assert len(active) == 1 and "Collections" in active[0]["content"]

    hist = eng.history(r2["id"])
    assert len(hist) == 2
    assert hist[0]["is_active"] == 1 and hist[1]["is_active"] == 0

    r3 = eng.update(r2["id"], "User completed Java Collections and Streams")
    assert r3["ok"] is True and r3["replaced_id"] == r2["id"]
    assert len(eng.history(r3["id"])) == 3


# 4. Delete a memory (verified)
def test_04_delete_memory_verified():
    eng = MemoryEngine(":memory:")
    r = eng.save("Temporary preference test", category="preference")
    d = eng.delete(r["id"])
    assert d["ok"] is True and d["verified"] is True
    assert eng.list_active() == []
    assert eng.delete(r["id"])["ok"] is False


# 5. Duplicate detection
def test_05_duplicate_detection():
    eng = MemoryEngine(":memory:")
    r1 = eng.save("I prefer short explanations.", category="preference", importance=0.6)
    r2 = eng.save("i prefer short explanations", category="preference", importance=0.9)
    assert r2["status"] == "duplicate"
    assert r2["id"] == r1["id"]
    rows = eng.list_active()
    assert len(rows) == 1 and rows[0]["importance"] == 0.9


# 6. Conflicting memories (never silently overwrite high-confidence with uncertain guess)
def test_06_conflicting_memory_keeps_high_confidence():
    eng = MemoryEngine(":memory:")
    r1 = eng.save("User uses Brave as default browser", category="workflow", confidence=0.95)
    r2 = eng.save("User maybe uses Chrome as default browser", category="workflow", confidence=0.45)
    assert r2["status"] == "conflict_kept_both"
    assert r2["related_id"] == r1["id"]
    active = eng.list_active()
    assert len(active) == 2
    hist = eng.history(r2["id"])
    assert any(rel["relation_type"] == "contradicts" for rel in hist[0]["relations"])


# 7. Empty memory database
def test_07_empty_database():
    eng = MemoryEngine(":memory:")
    assert eng.retrieve("anything") == []
    assert eng.list_active() == []
    assert eng.categories() == {}
    assert eng.format_prompt_context("java") == ""


# 8. Corrupted database recovery
def test_08_corrupted_database_recovery(tmp_path: Path):
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"THIS IS NOT A VALID SQLITE DATABASE" * 50)
    eng = MemoryEngine(db)
    assert eng.recovered_from_corruption is True
    assert eng.corrupt_backup_path is not None and eng.corrupt_backup_path.exists()
    r = eng.save("Recovered fresh memory", category="general")
    assert r["ok"] is True
    eng.stop()


# 9. Offline operation (pure SQLite + FTS5)
def test_09_offline_operation_zero_network(tmp_path: Path, monkeypatch):
    import socket

    def _no_net(*a, **kw):
        raise OSError("network disabled")

    monkeypatch.setattr(socket, "create_connection", _no_net)
    eng = MemoryEngine(tmp_path / "offline.db")
    r = eng.save("Offline note: preparing DSA graphs", category="learning")
    hits = eng.retrieve("DSA graphs")
    assert hits and hits[0]["id"] == r["id"]
    eng.update(r["id"], "Offline note: completed DSA graphs and trees")
    assert "trees" in eng.retrieve("DSA trees")[0]["content"]
    eng.stop()


# 10. Missing embedding model fallback
def test_10_missing_embedding_model_falls_back_cleanly():
    eng = MemoryEngine(":memory:", enable_embeddings=True)
    # Works cleanly whether or not sentence-transformers is installed
    eng.save("Learning SQL joins and indexing", category="learning")
    hits = eng.retrieve("SQL indexing")
    assert hits and "SQL" in hits[0]["content"]


# 11. Large memory database performance & bounded context
def test_11_large_database_fast_retrieval():
    eng = MemoryEngine(":memory:")
    with eng._lock:
        now = time.time()
        rows = [
            (
                "general",
                f"Background note number {i} about topic{i % 20} and misc workflow",
                f"background note number {i} about topic{i % 20} and misc workflow",
                f"general:topic{i % 20}",
                0.4,
                0.7,
                now - i,
                now - i,
                now - i,
                0,
                "bulk",
                1,
            )
            for i in range(1000)
        ]
        eng.db.executemany(
            """INSERT INTO memories(category, content, normalized_key, subject_key,
               importance, confidence, created_at, updated_at, last_accessed_at, access_count, source, is_active)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        eng.db.commit()
    eng.save("Sahaj completed Java Collections framework and HashMap internals", category="learning", importance=0.95)

    t0 = time.perf_counter()
    hits = eng.retrieve("Java Collections HashMap", limit=5)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert hits and "HashMap" in hits[0]["content"]
    assert len(hits) <= 5  # never dumps whole DB
    assert elapsed_ms < 150.0  # fast indexed FTS5 retrieval


# 12. Concurrent memory writes
def test_12_concurrent_writes(tmp_path: Path):
    eng = MemoryEngine(tmp_path / "conc.db")
    errors = []

    def worker(tid: int):
        try:
            for i in range(25):
                tag = f"wk{tid}item{i}"
                eng.save(
                    f"Completed milestone {tag} building module{tag} for track{tid}",
                    category="goal",
                    subject_key=f"goal:{tag}",
                )
                if i % 5 == 0:
                    eng.retrieve(f"milestone {tag}")
        except Exception as e:
            errors.append(e)

    ts = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors
    assert eng.categories().get("goal", 0) == 200
    eng.stop()


# 13. Database backup & restore + JSON export/import
def test_13_backup_restore_and_json_roundtrip(tmp_path: Path):
    eng = MemoryEngine(tmp_path / "src.db")
    eng.save("Building Panel AI interview platform", category="project", importance=0.9)
    bak = tmp_path / "backup.db"
    js = tmp_path / "export.json"

    assert eng.backup_db(bak)["ok"] is True
    assert eng.export_json(js)["exported_count"] == 1

    # Clear with explicit confirmation
    assert eng.clear_all(confirmed=False)["ok"] is False
    assert eng.clear_all(confirmed=True)["ok"] is True
    assert eng.list_active() == []

    # Restore from SQLite backup
    assert eng.restore_db(bak)["ok"] is True
    assert len(eng.list_active()) == 1

    # Import JSON into fresh DB
    eng2 = MemoryEngine(tmp_path / "dst.db")
    imp = eng2.import_json(js)
    assert imp["ok"] is True and imp["imported"] == 1
    assert "Panel AI" in eng2.list_active()[0]["content"]
    eng.stop()
    eng2.stop()


# 14. Invalid JSON imports
def test_14_invalid_json_imports(tmp_path: Path):
    eng = MemoryEngine(":memory:")
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    assert eng.import_json(bad_json)["ok"] is False

    wrong_ver = tmp_path / "ver.json"
    wrong_ver.write_text(json.dumps({"version": 99, "memories": []}), encoding="utf-8")
    assert eng.import_json(wrong_ver)["ok"] is False

    mixed = tmp_path / "mixed.json"
    mixed.write_text(json.dumps({
        "version": 1,
        "memories": [
            {"content": "Valid memory about React hooks", "category": "learning"},
            {"content": "my password is leakedValue123", "category": "general"},
            {"content": "", "category": "general"},
            "not-a-dict",
        ],
    }), encoding="utf-8")
    res = eng.import_json(mixed)
    assert res["ok"] is True
    assert res["imported"] == 1
    assert res["skipped_invalid_or_secret"] == 3


# 15. Secret detection
def test_15_secret_detection():
    eng = MemoryEngine(":memory:")
    for bad in ("api_key=abc123456789", "AQ.Ab8RN6DummyTokenForTestingOnly1234567890", "otp is 492018"):
        with pytest.raises(SecretRejected):
            eng.save(bad, category="general")
    assert extract_candidate("I prefer my password is SecretValue123") is None


# 16. Retrieval relevance & prompt context bounding
def test_16_bounded_prompt_context():
    eng = MemoryEngine(":memory:")
    for i in range(25):
        eng.save(f"Unrelated habit item {i} about morning tea", category="general", importance=0.4)
    eng.save("User prefers short explanations in Hinglish", category="preference", importance=0.95)
    ctx = eng.format_prompt_context("explanation preference", limit=5)
    lines = [l for l in ctx.splitlines() if l.strip()]
    assert len(lines) <= 5
    assert "short explanations" in ctx


# 17. Application restart & persistence
def test_17_restart_persistence(tmp_path: Path):
    db = tmp_path / "persist.db"
    m1 = Memory(db)
    m1.engine.save("Goal: land a software engineering internship in 2027", category="goal", importance=0.95)
    m1.db.close()

    m2 = Memory(db)
    hits = m2.engine.retrieve("software engineering internship")
    assert hits and "2027" in hits[0]["content"]
    m2.db.close()


# 18. Memory disabled mode + async extraction
def test_18_disabled_mode_and_async_extraction():
    eng = MemoryEngine(":memory:")
    assert extract_candidate("Set volume to 80") is None
    assert extract_candidate("What is my Java progress?") is None
    cand = extract_candidate("I completed Java Collections today")
    assert cand is not None and cand["category"] == "learning"

    # Disabled mode blocks automatic extraction while manual save still works
    eng.set_auto_memory(False)
    assert eng.extract_and_save("I prefer short explanations") is None
    eng.extract_async("I am building FinTrack AI")
    eng.flush_async()
    assert eng.list_active() == []
    assert eng.save("Manual preference stays allowed", category="preference")["ok"] is True

    # Re-enable async extraction
    eng.set_auto_memory(True)
    eng.extract_async("I prefer short explanations")
    eng.flush_async()
    assert any("short explanations" in r["content"] for r in eng.list_active())
    eng.stop()


# 19. Natural-language local command routing
@pytest.mark.parametrize(
    "text, expected_intent",
    [
        ("Remember that I prefer short explanations.", "memory_save"),
        ("What do you remember about my Java preparation?", "memory_search"),
        ("Show my saved memories", "memory_list"),
        ("Export my memory", "memory_export"),
        ("Disable auto memory", "memory_toggle"),
        ("Enable auto memory", "memory_toggle"),
        ("Forget my old project preference.", "memory_forget"),
    ],
)
def test_19_natural_language_memory_routing(text: str, expected_intent: str):
    cmd = CommandParser.parse(text)
    assert cmd is not None and cmd.intent == expected_intent
