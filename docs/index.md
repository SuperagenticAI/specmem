<div align="center" style="margin: 1.5rem 0 2rem 0;">
  <img src="assets/logo.png" alt="SpecMem Logo" width="128" style="border-radius: 24px;" />
  <h1>SpecMem 1.0</h1>
  <p><strong>Unified Pragmatic Memory for Every Coding Agent</strong></p>
  <p><em>The first-ever Agent Experience (AgentEx) platform built for AI coding agents.</em></p>
  <p>Python 3.11+ · Git · SQLite + FTS5 · Zero third-party runtime dependencies · Apache-2.0 · macOS & Linux</p>
</div>

A billing agent remembers that `parseInvoice` accepts integer cents. Someone refactors the parser to accept decimal dollars on another branch. **SpecMem** verifies the anchored file and AST symbol body against your active Git checkout *before* returning old advice, withholding stale guidance automatically while keeping the original record inspectable.

## Launch Film

<div style="position: relative; padding-bottom: 56.25%; height: 0; overflow: hidden; border-radius: 14px; margin: 1.25rem 0;">
  <iframe
    src="https://www.youtube.com/embed/H8ljeisf27A"
    title="SpecMem 1.0 Launch Film"
    style="position: absolute; top: 0; left: 0; width: 100%; height: 100%; border: 0;"
    allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
    allowfullscreen>
  </iframe>
</div>

---

## Install in one command

=== "One-line installer (macOS / Linux / WSL)"

    ```sh
    curl -fsSL https://super-agentic.ai/specmem/install.sh | sh
    ```

=== "uv tool"

    ```sh
    uv tool install specmem==1.0.0
    ```

=== "Run without installing"

    ```sh
    uvx --from 'specmem==1.0.0' specmem --help
    ```

=== "Add to Python project"

    ```sh
    uv add specmem
    ```

---

## Why SpecMem 1.0?

| Capability | What SpecMem 1.0 does |
| --- | --- |
| **Live Git & AST freshness** | Anchors memories to files and symbols, verifying Git blob SHA-1 and comment-insensitive AST symbol hashes at recall time. |
| **Zero runtime dependencies** | Pure Python 3.11+ + SQLite + FTS5 + BM25 + deterministic Reciprocal Rank Fusion (RRF). No server, no Docker, no cloud account. |
| **Deterministic ranking** | Stable tie-breaking invariant to randomly generated record UUIDs. Identical stores always return identical recall order. |
| **Cross-agent continuity** | Share one repository-scoped store across **Claude Code**, **Codex**, **Antigravity**, and **Grok Build** using the same `--agent` name. |
| **Task isolation & forgetting** | Temporary `--scope task --ttl 3600` notes never leak into permanent repo policy; `forget` deletes lineage and suppresses replay. |
| **Least-privilege MCP server** | Expose `specmem-mcp` to untrusted agents for recall and anchored proposals without granting approval or deletion rights. |

---

## Architecture at a glance

```mermaid
flowchart LR
    A[Claude Code · Codex · Antigravity · Grok Build] --> B[Hooks / CLI / specmem-mcp]
    B --> C[SpecMem 1.0 Core · SQLite + FTS5]
    C --> D[Live Git Worktree & AST Check]
    D -->|Fresh| E[Verified Context · untrusted_data: true]
    D -->|Changed| F[Stale Withheld · Inspectable via dream/list]
    C --> G[Incremental SQLite Symbol & Import Graph]
    C --> H[Optional Local Vector Indexes]
```

---

## Exploratory benchmark snapshot

In an independently audited exploratory evaluation of SpecMem `1.0.0b2` on our adaptation of 32 public `agent-memory-bench` tasks (`qwen3-coder-flash`, 2,400-char rendered budget), SpecMem recorded **17/32 (53.1%)** passing tasks vs **10/32 (31.2%)** without memory (**+21.9 pp**, +7 improved, 0 regressions).

- [Full Evaluation & Competitor Tables](evaluation.md)
- [Interactive Benchmark Hub](https://super-agentic.ai/benchmarks/specmem)
- [Step-by-step Reproduction Guide](https://github.com/SuperagenticAI/specmem/blob/main/benchmarks/REPRODUCE.md)

---

## Explore the documentation

- **[Installation](getting-started/installation.md)**: One-line `curl` installer, `uv`, optional vector backends, and `SPECMEM_HOME`.
- **[Quick Start](getting-started/quickstart.md)**: Remember, recall with `--expand-graph`, watch stale withholding live, and run `dream`.
- **[Architecture & Freshness](user-guide/architecture.md)**: How Git blob SHA-1, AST hashing, deterministic RRF, and the SQLite symbol graph work.
- **[Coding Agent Integrations](user-guide/agent-integrations.md)**: Setup for Claude Code, Codex, Antigravity, and Grok Build.
- **[CLI Reference](cli/index.md)** & **[Python SDK / MCP](api/index.md)**: Every command, flag, and Python API.
