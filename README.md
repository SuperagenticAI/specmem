# SpecMem

**Memory for coding agents that checks the code before answering.**

A billing agent remembers that `parseInvoice` accepts cents. Someone changes the parser to use decimals on another branch. SpecMem checks the file and symbol content before returning the old advice—withholding stale guidance automatically while keeping the original record available for inspection.

**1.0.0b2 · beta**

Python 3.11+ · Git · SQLite · Zero third-party runtime dependencies · Apache 2.0 · macOS and Linux

## Install with uv

```sh
uv tool install --pre specmem
# or run without installing:
uvx --from 'specmem==1.0.0b2' specmem install-hooks --apply
# or add to a Python project:
uv add --prerelease=allow specmem
```

## Try it in a Git checkout

```sh
specmem --agent billing remember "Use cents for parseInvoice" --file src/parser.py --symbol parseInvoice
specmem --agent billing recall parseInvoice --path src/parser.py --expand-graph
specmem --agent billing list
```

Keep the same `--agent` name to share one repository-scoped memory across Claude Code, Codex, Cursor, and Antigravity. A different agent starts with an isolated scope. Linked Git worktrees share a repository identity; file evidence is checked against the active worktree. Separate clones are isolated. Databases live under `~/.local/share/specmem` by default (override with `SPECMEM_HOME`).

## One-command harness setup

Generate minimal, prompt-cache-safe hooks and `specmem-mcp` configuration (dry-run by default; pass `--apply` to write):

```sh
specmem --agent billing install-hooks --harness claude-code --harness codex --harness cursor --harness antigravity --apply
```

## Four local retrieval layers

1. **Persistent verified memory (SQLite + FTS5 + BM25 + RRF):** Pure-Python Git blob SHA-1 freshness checks, AST/comment-insensitive symbol body hashing, task-local TTL scopes (`--scope task --ttl 3600`) so one-off instructions never leak into team policy, and contradiction detection (`--supersede-conflicts`).
2. **Live code & selective guidance (`code`, `guidance`):** Native `git grep` fast path over tracked working-tree files (including uncommitted edits) plus selective passage search over `AGENTS.md`, `CLAUDE.md`, `docs/*.md`, and `SKILL.md` frontmatter.
3. **Incremental SQLite symbol & import graph (`graph`, `recall --expand-graph`):** Cross-file Python, TypeScript/JavaScript, Go, and Rust import graph cached incrementally in SQLite by `(path, blob_oid)`.
4. **Opt-in raw event log & optional embeddings (`log-event`, `search-events`, `index`):** Append-only SQLite FTS5 session trajectory search (never auto-injected) and optional local disk vector indexes (flat, LanceDB, Chroma, Qdrant, AgentVectorDB). [Choose source access, a model and a storage backend](docs/retrieval.md).

## Offline consolidation (`dream`)

Run a non-mutating audit to surface expired task notes, stale anchored memories, near-duplicates, contradictions, and unanchored rules (optionally exporting an inspectable Markdown summary):

```sh
specmem --agent billing dream --export-md .specmem/MEMORY.md
```

## Embed in a coding harness

```python
from specmem import RepositoryMemory

with RepositoryMemory(".", "billing") as memory:
    proposal = memory.remember(
        "Confirm the unit before applying rounding",
        files=["src/parser.py"], symbols=["parseInvoice"],
        session="review-42", source="review-42:lesson-1",
        provider="code-review", propose=True,
    )
    context = memory.context("parseInvoice", paths=["src/parser.py"], expand_graph=True, limit=3, max_tokens=400)
```

Only accepted memories enter normal recall. Recalled text is always marked `untrusted_data: true`. SpecMem never starts a training job, executes test commands, scrapes a CLI login, or uploads project data.

### Observing a regression check

A trusted host can call `before = memory.snapshot(["src/parser.py", "tests/test_parser.py"])` immediately before starting its test runner, then pass that snapshot to `memory.record_check(before, command="pytest tests/test_parser.py", run_id="ci-42", exit_code=0, tests_run=9, provider="ci")`. A failing exit code, missing test count, or changed input yields no passing memory.

## Control memory

- `list` shows up to 500 current records and proposals. `accept ID` approves a proposal.
- `correct ID "replacement text" --revision 1` supersedes the old advice. Revision checks prevent lost updates.
- `forget ID --revision 1` removes the permitted record and related lineage and suppresses automatic replay.
- `export` prints all accepted and proposed records in the agent scope. `import FILE` previews a JSON import; add `--apply` to stage proposals.

For an untrusted agent, expose only `specmem-mcp --repo /absolute/repo --agent billing` (recall + anchored/task-scoped proposals; cannot approve, mutate existing records, forget, or switch agents).

SuperQode bundles this engine for Superagents. The standalone CLI keeps its own database; share selected records through reviewed exports.

[Migration from 0.2](docs/migration.md) · [Evaluation plan and comparisons](docs/evaluation.md) · [Changelog](CHANGELOG.md)
