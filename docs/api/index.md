# Python SDK & MCP Reference

SpecMem 1.0 exposes a clean, dependency-free Python SDK (`specmem`) for embedding verified repository memory directly inside custom coding harnesses, CI bots, and multi-agent orchestrators.

---

## `RepositoryMemory` (High-Level API)

```python
from specmem import RepositoryMemory

with RepositoryMemory(".", "billing") as memory:
    # 1. Stage or store a code-anchored decision
    rec = memory.remember(
        "Confirm currency unit before applying rounding",
        files=["src/parser.py"],
        symbols=["parseInvoice"],
        session="review-42",
        source="review-42:lesson-1",
        provider="code-review",
        propose=True,
    )

    # 2. Approve a proposal explicitly
    memory.accept(rec.id)

    # 3. Recall verified context bounded by token budget
    ctx = memory.context(
        "parseInvoice",
        paths=["src/parser.py"],
        expand_graph=True,
        limit=5,
        max_tokens=400,
    )
    for item in ctx.items:
        print(item.record.text, item.score, item.applicability)
```

---

## Recording Verified Test Checks (`record_check`)

Prevent agents from remembering flaky or non-passing test runs:

```python
from specmem import RepositoryMemory

with RepositoryMemory(".", "billing") as memory:
    # Capture file hashes immediately before running tests
    before = memory.snapshot(["src/parser.py", "tests/test_parser.py"])

    # ... run your test runner ...

    # Only records a passing check if exit_code == 0, tests_run > 0,
    # and none of the snapshotted files changed during the run.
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

## Key Exported Symbols (`specmem`)

| Symbol | Purpose |
| --- | --- |
| `RepositoryMemory` | Primary repository-scoped context manager (`remember`, `recall`, `context`, `accept`, `correct`, `forget`, `snapshot`, `record_check`, `dream`). |
| `SpecMemStore` | Low-level SQLite + FTS5 + deterministic RRF storage engine. |
| `SessionEventLog` | Opt-in append-only SQLite FTS5 raw event log (`log-event`, `search-events`). |
| `build_symbol_graph` / `related_files` | Incremental SQLite symbol & import graph across Python, TS/JS, Go, and Rust. |
| `search_guidance` | Bounded passage search over `AGENTS.md`, `CLAUDE.md`, `docs/*.md`, and `SKILL.md`. |
| `run_dream` | Offline non-mutating consolidation and Markdown report export. |
| `install_hooks` / `render_hooks` | Generate harness hooks and `specmem-mcp` configs (`SUPPORTED_HARNESSES`). |
| `git_blob_sha1` / `symbol_body_hashes` | Pure-Python Git blob SHA-1 and comment-insensitive AST symbol hashing. |
| `RevisionConflictError` / `ScopePermissionError` | Optimistic concurrency and scope-boundary exceptions. |

---

## MCP Server (`specmem-mcp`)

Start the stdio MCP server scoped to a single repository and agent:

```sh
specmem-mcp --repo /absolute/path/to/repo --agent billing
```

All recalled items returned over MCP carry `untrusted_data: true`, and write tools are strictly restricted to staging anchored or task-scoped proposals.
