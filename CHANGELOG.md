# SpecMem changelog

## 1.0.0

- Recall now breaks ranking ties using the source key and a digest of the record text. This removes the variation caused by random record IDs in our repeated file-overlap tests.
- Historical benchmark results describe 1.0.0b2. The source distribution excludes raw result and review files.

## 1.0.0b2 · beta

Hardened release candidate addressing all 32 independent release audit checks:

- **Conservative whole-module freshness (`specmem.freshness`, `specmem.repository`, `specmem.dream`, `specmem.core`):** Replaced partial symbol-window rescue with whole-module Python AST equality (exact byte checks for non-Python files and multi-file anchors), recomputed/cleared AST fingerprints on every `correct()`, and enforced `max_tokens` budgets on rescued hits.
- **Task isolation & expiry (`specmem.repository`, `specmem.vectors`, `specmem.core`, `specmem.mcp`):** Bound `scope="task"` records to active task/session handles so concurrent or new handles never see another task's temporary overrides, filtered expired rows before ranking limits and embedding calls, excluded task records from portable exports, enforced `scope="task"` on task-local phrases even when overridden, and tagged unanchored MCP proposals.
- **Strict contradiction policy:** Required opposite polarity in `find_conflicts()` so compatible additive rules are never retired, and retired direct opposite-polarity contradictions on `accept_proposal()`.
- **Safe config installation (`specmem.hooks`):** Preserved existing hook lists (`SessionStart`), refused to overwrite unparseable JSON/TOML or colliding `[mcp_servers.specmem]` tables, rejected symlinked config paths, and wrote atomically.
- **FTS5 event integrity & MCP resilience (`specmem.events`, `specmem.mcp`):** Passed original text to FTS5 `'delete'` commands (passing `integrity-check`), added `prune_expired()`, and added full boundary validation + exception guards on MCP requests.
- **Fast & accurate incremental symbol graph (`specmem.graph`, `specmem.guidance`):** Cached unresolved import expressions with an `lstat` fast-path (cutting 5,000-file warm graph time from ~428 ms to ~38 ms and immediately resolving newly added dependencies), and fixed frontmatter parsing for description-only `SKILL.md` files.

## 1.0.0b1 · beta

- **Pure-Python Git blob SHA-1 & symbol-body freshness (`specmem.freshness`):** Eliminated per-file `git hash-object` subprocess calls during `snapshot()`, and added Python AST + multi-language comment-stripped symbol hashing so comment-only edits do not falsely invalidate anchored memories while real logic changes still withhold stale advice.
- **Task-local TTL scope & contradiction detection:** Added `scope="task"` with automatic expiration (`ttl_seconds`) so one-off task instructions never leak into team policy, plus `find_conflicts()` and `supersede_conflicts=True` to retire contradictory rules cleanly.
- **Anchored MCP proposals:** Extended `specmem-mcp` `propose` with `files`, `symbols`, `scope`, `ttl_seconds`, and automatic tracked-file/symbol anchor extraction when omitted.
- **Native `git grep` fast path & incremental SQLite symbol graph:** Accelerated `search_code` via `git grep`, lifted the 500-file graph cap to 5,000 files, added Go & Rust import parsing, and cached per-file graph edges in SQLite keyed by `(path, blob_oid)`.
- **Opt-in raw session event log (`specmem.events`):** Added append-only SQLite FTS5 trajectory logging (`log_event`, `search_events`) with agent isolation, TTL, and `forget_session` support (never auto-injected).
- **One-command harness hooks (`specmem.hooks`) & offline Dreaming (`specmem.dream`):** Added `install-hooks` for Claude Code, Codex, Cursor, and Antigravity, non-mutating `dream` consolidation with optional Markdown export, and full CLI exposure (`guidance`, `graph`, `dream`, `install-hooks`, `log-event`, `search-events`, `recall --expand-graph`).

## 1.0.0a3 · local development preview

Added selective Markdown guidance passage search (`AGENTS.md`, `CLAUDE.md`, `docs/*.md`), `SKILL.md` frontmatter description discovery (bounded, read-only, never auto-executed or auto-promoted), and a zero-dependency symbol & local import graph (`build_symbol_graph`, `related_files`, `recall(..., expand_graph=True)`) for dependency-aware coding memory retrieval.

## 1.0.0a2 · local development preview

Added live tracked source search, opt-in MCP source access and disposable disk indexes for optional embeddings. The default installation keeps zero third-party runtime requirements.

## 1.0.0a1 · local development preview

The primary distribution now provides Git-aware coding memory through Python, JSON commands and a scoped MCP server. Runtime dependencies are Python, SQLite and Git. The 0.2.x Python API, CLI and vector store are incompatible. See the [migration guide](docs/migration.md) and the preserved 0.2.2 history in the source repository.
