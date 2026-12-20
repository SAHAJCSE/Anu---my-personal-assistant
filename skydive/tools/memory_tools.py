"""Local-first long-term memory tools (SQLite + FTS5; secrets are rejected automatically)."""
from __future__ import annotations

from pathlib import Path

from ..memory import SecretRejected
from . import tool


@tool("remember_fact", "Save a durable memory about the user (preference, goal, project, learning, decision, workflow). "
      "NEVER store passwords, keys, tokens, OTPs, or ID numbers.",
      {"category": {"type": "string"}, "content": {"type": "string"},
       "importance": {"type": "number"}}, ["category", "content"])
def remember_fact(ctx, category: str, content: str, importance: float = 0.75) -> str:
    try:
        res = ctx.memory.engine.save(
            content=content, category=category, importance=importance, confidence=0.9, source="tool"
        )
        status = res.get("status", "saved")
        return f"Saved (#{res['id']}, {status})"
    except SecretRejected as e:
        return f"REFUSED: {e}"
    except ValueError as e:
        return f"ERROR: {e}"


@tool("recall_facts", "Search saved long-term memories by keywords and/or category.",
      {"query": {"type": "string"}, "category": {"type": "string"}, "limit": {"type": "integer"}})
def recall_facts(ctx, query: str | None = None, category: str | None = None, limit: int = 12) -> str:
    rows = ctx.memory.engine.retrieve(query=query or "", limit=limit, category=category, update_access=True)
    return "\n".join(f"#{r['id']} [{r['category']}] {r['content']}" for r in rows) or "Nothing found."


@tool("update_memory", "Update an existing memory by id (preserves version history).",
      {"memory_id": {"type": "integer"}, "content": {"type": "string"}, "category": {"type": "string"}},
      ["memory_id", "content"])
def update_memory(ctx, memory_id: int, content: str, category: str | None = None) -> str:
    try:
        res = ctx.memory.engine.update(memory_id, content, category=category)
        if not res.get("ok"):
            return f"ERROR: {res.get('error', 'update failed')}"
        return f"Updated memory #{memory_id} -> #{res['id']}"
    except SecretRejected as e:
        return f"REFUSED: {e}"


@tool("forget_fact", "Permanently delete one saved memory by id and verify deletion.",
      {"fact_id": {"type": "integer"}}, ["fact_id"])
def forget_fact(ctx, fact_id: int) -> str:
    res = ctx.memory.engine.delete(fact_id)
    if res.get("ok") and res.get("verified"):
        return f"Deleted and verified memory #{fact_id}"
    return f"ERROR: {res.get('error', 'no such memory')}"


@tool("list_memory_categories", "List saved memory categories and counts.")
def list_memory_categories(ctx) -> str:
    cats = ctx.memory.engine.categories()
    return "\n".join(f"- {k}: {v}" for k, v in cats.items()) or "No memories saved yet."


@tool("memory_history", "Inspect revision history of a memory (or recent changes if memory_id omitted).",
      {"memory_id": {"type": "integer"}})
def memory_history(ctx, memory_id: int | None = None) -> str:
    rows = ctx.memory.engine.history(memory_id=memory_id, limit=15)
    if not rows:
        return "No history found."
    lines = []
    for r in rows:
        state = "active" if r.get("is_active") else "archived"
        lines.append(f"#{r['id']} [{r['category']}/{state}] {r['content']}")
    return "\n".join(lines)


@tool("export_memories", "Export local memories to a JSON file in data/backups or Downloads.",
      {"filename": {"type": "string"}})
def export_memories(ctx, filename: str = "anu_memories_export.json") -> str:
    safe_name = Path(filename).name
    if not safe_name.endswith(".json"):
        safe_name += ".json"
    out = ctx.settings.data_dir / "backups" / safe_name
    res = ctx.memory.engine.export_json(out)
    return f"Exported {res['exported_count']} memories to {res['path']}"


@tool("set_auto_memory", "Enable or disable automatic long-term memory extraction.",
      {"enabled": {"type": "boolean"}}, ["enabled"])
def set_auto_memory(ctx, enabled: bool) -> str:
    ctx.memory.engine.set_auto_memory(bool(enabled))
    return f"Automatic memory {'enabled' if enabled else 'disabled'}."


@tool("clear_all_memories", "Clear ALL saved memories. Requires explicit confirmed=true.",
      {"confirmed": {"type": "boolean"}}, ["confirmed"])
def clear_all_memories(ctx, confirmed: bool = False) -> str:
    res = ctx.memory.engine.clear_all(confirmed=bool(confirmed))
    if not res.get("ok"):
        return f"REFUSED: {res.get('error', 'explicit confirmation required')}"
    return f"Cleared {res['deleted_count']} memories (remaining={res['remaining']})."
