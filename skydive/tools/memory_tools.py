"""Let the model read/write long-term memory (secrets are rejected by Memory)."""
from __future__ import annotations

from ..memory import SecretRejected
from . import tool


@tool("remember_fact", "Save a durable fact about the user (preference, goal, habit, decision). "
      "category e.g. preference/goal/habit/learning/decision. NEVER store passwords, keys or ID numbers.",
      {"category": {"type": "string"}, "content": {"type": "string"}}, ["category", "content"])
def remember_fact(ctx, category: str, content: str) -> str:
    try:
        return f"Saved (#{ctx.memory.remember(category, content)})"
    except SecretRejected as e:
        return f"REFUSED: {e}"


@tool("recall_facts", "Search saved facts by keywords and/or category.",
      {"query": {"type": "string"}, "category": {"type": "string"}})
def recall_facts(ctx, query: str | None = None, category: str | None = None) -> str:
    rows = ctx.memory.recall(query, category)
    return "\n".join(f"#{r['id']} [{r['category']}] {r['content']}" for r in rows) or "Nothing found."


@tool("forget_fact", "Delete one saved fact by id (only when the user asks).",
      {"fact_id": {"type": "integer"}}, ["fact_id"])
def forget_fact(ctx, fact_id: int) -> str:
    return "Forgotten" if ctx.memory.forget(fact_id) else "ERROR: no such fact"
