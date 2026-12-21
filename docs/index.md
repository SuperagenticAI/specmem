# SpecMem

**Memory for coding agents that checks the code before answering.**

A billing agent remembers that `parseInvoice` accepts cents. Someone changes the parser to use decimals on another branch. SpecMem checks the file and symbol content before returning the old advice—withholding stale guidance automatically while keeping the original record available for inspection.

**1.0.0**

Python 3.11+ · Git · SQLite · Zero third-party runtime dependencies · Apache 2.0 · macOS and Linux

## Install with uv

```sh
uv tool install specmem==1.0.0
# or run without installing:
uvx --from 'specmem==1.0.0' specmem install-hooks --apply
# or add to a Python project:
uv add specmem
```

## Try it in a Git checkout

```sh
specmem --agent billing remember "Use cents for parseInvoice" --file src/parser.py --symbol parseInvoice
specmem --agent billing recall parseInvoice --path src/parser.py --expand-graph
specmem --agent billing list
```

Keep the same `--agent` name to share one repository-scoped memory across Claude Code, Codex, Cursor, and Antigravity. Linked Git worktrees share a repository identity; file evidence is checked against the active worktree. Databases live under `~/.local/share/specmem` by default (`SPECMEM_HOME` overrides).

## One-command harness setup

```sh
specmem --agent billing install-hooks --harness claude-code --harness codex --harness cursor --harness antigravity --apply
```

## Four local retrieval layers

1. **Persistent verified memory:** SQLite + FTS5 + BM25 + deterministic RRF (invariant to record UUIDs), pure-Python Git blob SHA-1 freshness, AST/comment-insensitive symbol body hashing, task-local TTL (`--scope task`), and contradiction detection (`--supersede-conflicts`).
2. **Live code & selective guidance:** Native `git grep` fast path (`code`) plus bounded passage search (`guidance`) over `AGENTS.md`, `CLAUDE.md`, `docs/*.md`, and `SKILL.md` frontmatter.
3. **Incremental SQLite symbol & import graph:** Cross-file Python, TypeScript/JavaScript, Go, and Rust dependency graph (`graph`, `recall --expand-graph`) cached by `(path, blob_oid)`.
4. **Opt-in raw event log & optional embeddings:** Append-only SQLite FTS5 event search (`log-event`, `search-events`) and optional local disk vector indexes (flat, LanceDB, Chroma, Qdrant, AgentVectorDB). [Choose source access, a model and a storage backend](retrieval.md).

## Exploratory benchmarks

In an independently audited exploratory evaluation of SpecMem `1.0.0b2` on our adaptation of 32 public `agent-memory-bench` tasks (`qwen3-coder-flash`, 2,400-char memory budget), SpecMem recorded **17/32 (53.1%)** passing tasks vs **10/32 (31.2%)** without memory (+7 improved, 0 regressed). See [Evaluation & Benchmarks](evaluation.md) and the full [reproduction guide](https://github.com/SuperagenticAI/specmem/blob/main/benchmarks/REPRODUCE.md).

## Offline consolidation (`dream`)

```sh
specmem --agent billing dream --export-md .specmem/MEMORY.md
```

Audits expired task notes, stale anchored memories, near-duplicates, contradictions, and unanchored rules without mutating SQLite state.

[Migration from 0.2](migration.md) · [Evaluation plan and comparisons](evaluation.md) · [Changelog](https://github.com/SuperagenticAI/specmem/blob/main/CHANGELOG.md)
