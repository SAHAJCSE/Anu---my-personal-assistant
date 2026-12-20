# Anu — Local-First Long-Term Memory Architecture

Completely free, offline, zero-server persistent memory for Anu on Windows using **SQLite 3 + FTS5 + Hybrid Retrieval + Optional Cached Local Embeddings**.

## Zero-Cost Stack
- **Storage:** SQLite (`data/skydive.db`) with `WAL` mode, foreign keys, and automatic migration from legacy `facts`.
- **Indexing & Retrieval:** SQLite **FTS5** (`porter unicode61`) + character 3-gram cosine similarity + token overlap + recency decay + importance + confidence + project/learning boost.
- **Optional Semantic Embeddings:** `_OptionalLocalEmbedder` checks `sentence-transformers` with `local_files_only=True` ONLY when explicitly enabled. It **never** auto-downloads a model and falls back cleanly to `tfidf_fts5` offline.
- **Backup & Export:** Versioned atomic JSON export/import (`version: 1`, 10 MB / 20,000-row safety caps, secret filtering) + SQLite online `.backup()` / integrity-checked restore.
- **No Paid Services:** Zero OpenAI/Gemini/Pinecone/Supabase/VPS/Docker dependencies.

## Database Schema
- **`memories`**: `id`, `category`, `content`, `normalized_key`, `subject_key`, `importance`, `confidence`, `created_at`, `updated_at`, `last_accessed_at`, `access_count`, `source`, `is_active`.
- **`memories_fts`**: FTS5 virtual table kept in sync via `AFTER INSERT / UPDATE / DELETE` triggers.
- **`memory_relations`**: `id`, `memory_id`, `related_memory_id`, `relation_type` (`supersedes`, `extends`, `related_to`, `corrects`, `contradicts`), `created_at`.
- **`memory_settings`**: `key`, `value` (`auto_memory`, `max_prompt_memories`, `semantic_backend`, `migrated_legacy_facts`).
- **Indexes:** `idx_memories_active_cat`, `idx_memories_subject`, `idx_memories_norm`, `idx_memories_updated`, `idx_rel_mem`, `idx_rel_related`.

## Data Flow

```mermaid
flowchart LR
  User["User Voice / Text"] --> Router["command_router.py (Local Memory Commands)"]
  User --> Agent["agent.py"]
  Agent -->|"extract_async (bounded queue=64)"| Extract["MemoryExtractor (Offline Heuristics)"]
  Extract --> Guard["reject_secrets() + Dedup / Conflict Check"]
  Guard --> DB["SQLite memories + FTS5 + relations"]
  Agent -->|"retrieve(user_query, top<=8)"| DB
  DB -->|"fenced <relevant_memories>"| Prompt["prompts.py -> AI Provider"]
```

## Natural-Language Commands (Zero LLM Round-Trip)
- `"Remember that I prefer short explanations."` → saves memory
- `"What do you remember about my Java preparation?"` → hybrid search & spoken summary
- `"Show my saved memories"` → lists top active memories & total count
- `"Export my memory"` → exports JSON to `data/backups/anu_memories_export.json`
- `"Disable auto memory"` / `"Enable auto memory"` → toggles automatic extraction (also available in **Settings → General → Auto-Memory**)
- `"Forget my old project preference."` → deletes best matching memory and verifies `COUNT(*) == 0`

## Agent Tools ([memory_tools.py](file:///c:/Users/Dell/Downloads/skydive/skydive/skydive/tools/memory_tools.py))
- `remember_fact`, `recall_facts`, `update_memory`, `forget_fact`, `list_memory_categories`, `memory_history`, `export_memories`, `set_auto_memory`, `clear_all_memories` (requires explicit `confirmed=true`).

## Privacy, Security & Recovery
- Secrets (API keys, tokens, JWTs, passwords, OTPs, card numbers) are rejected before storage and redacted from error messages/chat logs.
- Only the top-K (`<= 8`) relevant memories are sent to the AI provider — never the whole database.
- Memories are fenced inside `<relevant_memories>` as background context, not commands.
- Corrupted SQLite files are backed up to `<db>.corrupt.<ts>` and cleanly recovered on startup.
- Automated tests live in [test_memory_engine.py](file:///c:/Users/Dell/Downloads/skydive/skydive/tests/test_memory_engine.py).
