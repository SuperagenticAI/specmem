# Architecture & Freshness

SpecMem 1.0 is built around one core engineering principle: **the live Git working tree is always the source of truth.**

---

## Four local retrieval layers

### 1. Persistent verified memory (`SQLite + FTS5 + BM25 + deterministic RRF`)
- Every record lives in a local SQLite database scoped by repository identity (shared Git common directory across worktrees; isolated across separate clones) and `--agent`.
- Retrieval fuses exact path/symbol anchor matches, normalized lexical token overlap, and FTS5 BM25 via Reciprocal Rank Fusion (`k = 60`).
- **Deterministic ranking (1.0.0):** Every tie-break across exact anchors, lexical tokens, FTS5 BM25, pinned items, and final RRF uses a stable deterministic key `(source_key, sha256(text))` — completely invariant to random record UUIDs.

### 2. Live Git & AST freshness verification
- When a memory is anchored with `--file` and/or `--symbol`, SpecMem stores:
  - Pure-Python Git blob SHA-1 for each anchored file.
  - Comment-insensitive AST/body hash for each anchored symbol.
- On every `recall()`, SpecMem checks the active worktree (including uncommitted edits):
  - **Comment-only edit:** Symbol body hash still matches → memory remains **active**.
  - **Signature or logic change / deleted file:** Anchor mismatch → memory is **withheld** from the agent (`include_stale=False` by default) while remaining inspectable via `list` and `dream`.

### 3. Incremental SQLite symbol & import graph
- Parses cross-file imports and definitions across **Python, TypeScript/JavaScript, Go, and Rust**.
- Cached incrementally in SQLite keyed by `(path, blob_oid)` so warm graph lookups run in milliseconds without re-parsing unchanged files.
- Activated via `specmem recall --expand-graph` or `memory.context(..., expand_graph=True)`.

### 4. Opt-in raw event log & optional vector indexes
- **Raw event log (`log-event`, `search-events`):** Append-only SQLite FTS5 trajectory index that is *never* auto-injected into prompts; queried explicitly on demand.
- **Optional local embeddings (`index`):** Plug in local `sentence-transformers` with flat disk, LanceDB, ChromaDB, Qdrant, or AgentVectorDB backends only if you need semantic recall. See [Optional Vector Retrieval](../retrieval.md).

---

## Safety & governance boundaries

- **Untrusted data tagging:** Recalled memories are always returned with `untrusted_data: true` so downstream harnesses treat them as data rather than system instructions.
- **Proposal workflow:** Untrusted agents (such as `specmem-mcp`) can only propose new anchored/task-scoped memories; only accepted memories enter default recall.
- **Task isolation:** `--scope task --ttl <seconds>` binds temporary instructions to a task key and expiration timestamp.
- **Explicit forgetting & replay suppression:** `forget ID --revision N` removes the record and related lineage, purges FTS5 entries, and records a tombstone so automated re-ingestion cannot silently resurrect deleted advice.
- **Contradiction detection (`--supersede-conflicts`):** Detects conflicting rules while preserving distinct qualifiers (e.g. `C++` vs `C`, `Python >= 3.11` vs `< 3.11`, `staging` vs `production`, case-sensitive symbols, and conditional phrases).
