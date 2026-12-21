<p align="center">
  <img src="https://raw.githubusercontent.com/SuperagenticAI/specmem/main/docs/assets/logo.png" alt="SpecMem Logo" width="140" />
</p>

<h1 align="center">SpecMem</h1>

<p align="center">
  <strong>Unified Pragmatic Memory for Every Coding Agent</strong><br/>
  <em>The first-ever Agent Experience (AgentEx) platform built for AI coding agents.</em>
</p>

<p align="center">
  <a href="https://github.com/SuperagenticAI/specmem/actions/workflows/ci.yml"><img src="https://github.com/SuperagenticAI/specmem/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://pypi.org/project/specmem/"><img src="https://img.shields.io/badge/PyPI-1.0.0-0D8A53?style=flat-square" alt="PyPI 1.0.0" /></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.11+-3776AB?style=flat-square" alt="Python 3.11+" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square" alt="Apache 2.0" /></a>
  <a href="https://superagenticai.github.io/specmem/"><img src="https://img.shields.io/badge/deps-zero%20runtime-10B981?style=flat-square" alt="Zero Dependencies" /></a>
</p>

<p align="center">
  <a href="https://superagenticai.github.io/specmem/"><strong>📚 Documentation</strong></a> ·
  <a href="https://super-agentic.ai/specmem"><strong>🌐 Website</strong></a> ·
  <a href="https://super-agentic.ai/benchmarks/specmem"><strong>📊 Benchmarks</strong></a> ·
  <a href="https://pypi.org/project/specmem/"><strong>📦 PyPI</strong></a> ·
  <a href="CHANGELOG.md"><strong>📝 Changelog</strong></a>
</p>

---

## Launch Film

<p align="center">
  <a href="https://www.youtube.com/watch?v=H8ljeisf27A">
    <img src="https://img.youtube.com/vi/H8ljeisf27A/maxresdefault.jpg" alt="Watch the SpecMem 1.0 Launch Film" width="760" />
  </a>
  <br/>
  <a href="https://www.youtube.com/watch?v=H8ljeisf27A"><strong>▶ Watch SpecMem 1.0 Launch Film on YouTube</strong></a>
</p>

---

## Why SpecMem 1.0?

Coding agents generate code fast, then start the next session knowing nothing. Worse, when teams bolt on generic chat memory, **stale advice silently poisons new sessions**:

> A billing agent remembers that `parseInvoice` expects **integer cents**. Someone refactors `src/parser.py` to accept **decimal dollars** on another branch. Generic vector/chat memory still injects *"Use integer cents"* because the keywords match.
>
> **SpecMem** checks the anchored file's Git blob SHA-1 and comment-insensitive AST symbol body hash against your live working tree *before* answering, **automatically withholding stale advice** while keeping the original record inspectable.

### Key principles
- **Zero third-party runtime dependencies:** Pure Python 3.11+, Git, and SQLite + FTS5. No Docker, no cloud account, no background daemon.
- **Deterministic ranking (`1.0.0`):** Exact anchors, lexical tokens, FTS5 BM25, and Reciprocal Rank Fusion break ties via a stable content/source key, 100% invariant to random record UUIDs.
- **One repository-scoped memory across agents:** Share verified decisions seamlessly across **Claude Code**, **Codex**, **Antigravity**, and **Grok Build** using the same `--agent` name.
- **Prompt-cache-safe & explicit control:** No silent auto-memory dumping kilobytes of unpruned notes on session start. Task-local TTL scopes (`--scope task`), revision-checked corrections, and tombstone-backed `forget`.

---

## Installation

### One-line `curl` installer (macOS, Linux, WSL; no `sudo`)

```sh
curl -fsSL https://super-agentic.ai/specmem/install.sh | sh
```

### Or install with `uv`

```sh
# Install globally as a CLI tool (specmem + specmem-mcp)
uv tool install specmem==1.0.0

# Run without installing
uvx --from 'specmem==1.0.0' specmem install-hooks --apply

# Add to a Python project
uv add specmem
```

> **Optional vector indexes:** SpecMem needs zero external packages by default. To enable optional local semantic search, pass `--extras embeddings,lancedb` (or `chroma`, `qdrant`, `agentvectordb`). See [Optional Vector Retrieval](https://superagenticai.github.io/specmem/retrieval/).

---

## Quick Start

### 1. Remember & recall with live Git verification

```sh
# Anchor a decision to a tracked file and symbol
specmem --agent billing remember \
  "Use integer cents for parseInvoice" \
  --file src/parser.py \
  --symbol parseInvoice

# Recall with live Git freshness check + SQLite import-graph expansion
specmem --agent billing recall parseInvoice \
  --path src/parser.py \
  --expand-graph

# Inspect active records and pending proposals
specmem --agent billing list
```

Linked Git worktrees share one repository identity; file evidence is checked against the active worktree. Separate clones remain isolated. Databases live under `~/.local/share/specmem` by default (override with `SPECMEM_HOME`).

### 2. Connect your coding agents in one command

Generate minimal, prompt-cache-safe hooks and `specmem-mcp` configuration (dry-run by default; add `--apply` to write):

```sh
specmem --agent billing install-hooks \
  --harness claude-code \
  --harness codex \
  --harness antigravity \
  --apply
```

### 3. Least-privilege MCP server (`specmem-mcp`)

Expose read-only recall and anchored/task-scoped proposals to any MCP client (**Claude Code**, **Codex**, **Antigravity**, **Grok Build**):

```sh
specmem-mcp --repo /absolute/path/to/repo --agent billing
```

Untrusted MCP clients cannot approve proposals, mutate existing records, call `forget`, or switch agent/repo scopes. All recalled items carry `untrusted_data: true`.

---

## Architecture: Four Local Retrieval Layers

```mermaid
flowchart LR
    A[Claude Code · Codex · Antigravity · Grok Build] --> B[Hooks / CLI / specmem-mcp]
    B --> C[SpecMem 1.0 Core · SQLite + FTS5 + Deterministic RRF]
    C --> D[Live Git Blob SHA-1 & AST Symbol Check]
    D -->|Fresh| E[Verified Context · untrusted_data: true]
    D -->|Changed| F[Stale Withheld · Inspectable via list / dream]
    C --> G[Incremental SQLite Symbol & Import Graph]
    C --> H[Opt-In Event Log & Optional Vector Indexes]
```

1. **Persistent verified memory (`SQLite + FTS5 + BM25 + deterministic RRF`):** Pure-Python Git blob SHA-1 freshness checks, AST/comment-insensitive symbol body hashing, task-local TTL scopes (`--scope task --ttl 3600`), and qualifier-aware contradiction detection (`--supersede-conflicts`).
2. **Live code & selective guidance (`code`, `guidance`):** Native `git grep` fast path over tracked working-tree files (including uncommitted edits) plus bounded passage search over `AGENTS.md`, `CLAUDE.md`, `docs/*.md`, and `SKILL.md` frontmatter.
3. **Incremental SQLite symbol & import graph (`graph`, `recall --expand-graph`):** Cross-file Python, TypeScript/JavaScript, Go, and Rust import graph cached incrementally in SQLite by `(path, blob_oid)`.
4. **Opt-in raw event log & optional embeddings (`log-event`, `search-events`, `index`):** Append-only SQLite FTS5 session trajectory search (never auto-injected) and optional local disk vector indexes (flat, LanceDB, Chroma, Qdrant, AgentVectorDB).

---

## Offline Consolidation (`dream`)

Run a non-mutating audit to surface expired task notes, stale anchored memories, near-duplicates, contradictions, and unanchored rules (optionally exporting an inspectable Markdown summary):

```sh
specmem --agent billing dream --export-md .specmem/MEMORY.md
```

---

## Embed in a Python Coding Harness

```python
from specmem import RepositoryMemory

with RepositoryMemory(".", "billing") as memory:
    # Stage a grounded proposal anchored to live code
    proposal = memory.remember(
        "Confirm the unit before applying rounding",
        files=["src/parser.py"],
        symbols=["parseInvoice"],
        session="review-42",
        source="review-42:lesson-1",
        provider="code-review",
        propose=True,
    )

    # Recall fresh, token-bounded context
    context = memory.context(
        "parseInvoice",
        paths=["src/parser.py"],
        expand_graph=True,
        limit=3,
        max_tokens=400,
    )
```

### Observing a verified regression check

A trusted host can snapshot input files before running tests and record a passing memory only when `exit_code == 0`, `tests_run > 0`, and no snapshotted files changed mid-run:

```python
before = memory.snapshot(["src/parser.py", "tests/test_parser.py"])
# ... run tests ...
memory.record_check(
    before,
    command="pytest tests/test_parser.py",
    run_id="ci-42",
    exit_code=0,
    tests_run=9,
    provider="ci",
)
```

---

## Memory Lifecycle Controls

- `list`: Inspect up to 500 active records and staged proposals.
- `accept ID`: Approve a proposal so it enters default recall.
- `correct ID "replacement" --revision 1`: Supersede old advice with optimistic concurrency checks.
- `forget ID --revision 1`: Delete the record and lineage, purge FTS5 indexes, and suppress replay.
- `export` / `import FILE [--apply]`: Portable JSON export and reviewed proposal import.

---

## Audited Exploratory Benchmarks

In one independently audited exploratory evaluation of **SpecMem `1.0.0b2`** using our adaptation of 32 public [`agent-memory-bench`](https://github.com/GiulioDER/agent-memory-bench) tasks (`qwen3-coder-flash`, max 2,400 rendered chars / ~600 estimated tokens), the harness recorded **17/32 (53.1%)** successful tasks with SpecMem and **10/32 (31.2%)** without memory (**+21.9 pp**, +7 improved, 0 regressed). In the same adaptation, hosted Supermemory recorded 21/32 (65.6%), local `claude-mem` 17/32 (53.1%), local Mem0 15/32 (46.9%), ClickHouse Loom 14/32 (43.8%), and Membrick 14/32 (43.8%).

*These results describe one configuration and one run per task; `1.0.0` additionally fixes non-deterministic UUID tie-breaking discovered during the audit.*

- **[Interactive Benchmark Hub](https://super-agentic.ai/benchmarks/specmem)**
- **[Full Audited Benchmark Summary](benchmarks/results/SUMMARY_B1_B4.md)**
- **[Step-by-Step Reproduction Guide (CLI + Docker)](benchmarks/REPRODUCE.md)**

---

## Documentation

Full documentation is published at **[superagenticai.github.io/specmem](https://superagenticai.github.io/specmem/)**:

| Guide | Description |
| --- | --- |
| [Installation](https://superagenticai.github.io/specmem/getting-started/installation/) | One-line `curl` installer, `uv`, optional vector extras, and `SPECMEM_HOME` |
| [Quick Start](https://superagenticai.github.io/specmem/getting-started/quickstart/) | Remember, recall with `--expand-graph`, stale withholding, and `dream` |
| [Architecture & Freshness](https://superagenticai.github.io/specmem/user-guide/architecture/) | Four retrieval layers, Git/AST hashing, deterministic RRF, and safety boundaries |
| [Coding Agent Integrations](https://superagenticai.github.io/specmem/user-guide/agent-integrations/) | Hooks and `specmem-mcp` for Claude Code, Codex, Antigravity, and Grok Build |
| [CLI Reference](https://superagenticai.github.io/specmem/cli/) | Every command, flag, and workflow |
| [Python SDK & MCP](https://superagenticai.github.io/specmem/api/) | `RepositoryMemory`, `SpecMemStore`, `record_check`, and `specmem-mcp` |
| [Optional Vector Retrieval](https://superagenticai.github.io/specmem/retrieval/) | Local embeddings and optional LanceDB / Chroma / Qdrant / AgentVectorDB indexes |
| [Evaluation & Benchmarks](https://superagenticai.github.io/specmem/evaluation/) | Methodology, audited tables, and local reproduction |
| [Migration from 0.2](https://superagenticai.github.io/specmem/migration/) | Upgrading from legacy 0.2.2 (`legacy/0.2.2`) to SpecMem 1.0 |

---

## License

Apache 2.0. Built by [Superagentic AI](https://super-agentic.ai).
