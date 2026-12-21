# CLI Reference

Every command accepts global options before the subcommand:

```sh
specmem --repo . --agent <name> <command> [options]
```

---

## Memory lifecycle commands

### `remember`
Store a verified memory (or stage a proposal with `--propose`):

```sh
specmem --agent billing remember "Use integer cents for parseInvoice" \
  --file src/parser.py \
  --symbol parseInvoice \
  --supersede-conflicts
```

Task-scoped temporary note with TTL:

```sh
specmem --agent billing remember "Skip slow integration suite for this PR" \
  --scope task --ttl 3600
```

### `recall`
Retrieve fresh, verified memories ranked by exact anchors, lexical tokens, and FTS5 BM25 with deterministic RRF:

```sh
specmem --agent billing recall "parseInvoice rounding" \
  --path src/parser.py \
  --expand-graph \
  --limit 5 \
  --max-tokens 600
```

### `list`
List up to 500 active records and pending proposals in the agent scope:

```sh
specmem --agent billing list
```

### `accept`
Approve a staged proposal so it enters normal recall:

```sh
specmem --agent billing accept <RECORD_ID>
```

### `correct`
Supersede an existing record with revision-checked optimistic concurrency:

```sh
specmem --agent billing correct <RECORD_ID> "parseInvoice now accepts decimal dollars" --revision 1
```

### `forget`
Permanently delete a record and its lineage, purge search indexes, and block automatic replay:

```sh
specmem --agent billing forget <RECORD_ID> --revision 1
```

---

## Code, guidance & graph commands

### `code`
Native `git grep` fast path over tracked working-tree files (including uncommitted edits):

```sh
specmem code "parseInvoice"
```

### `guidance`
Selective bounded passage search over `AGENTS.md`, `CLAUDE.md`, `docs/*.md`, and `SKILL.md` frontmatter:

```sh
specmem guidance "billing rounding rules"
```

### `graph`
Inspect or query the incremental SQLite symbol & import graph:

```sh
specmem graph --path src/parser.py
```

---

## Events, consolidation & portability

### `log-event` & `search-events`
Append and search opt-in raw session trajectories in SQLite FTS5 (never auto-injected):

```sh
specmem --agent billing log-event --session s-42 "Fixed timeout in billing worker"
specmem --agent billing search-events "billing worker timeout"
```

### `dream`
Non-mutating offline audit surfacing stale anchors, expired task notes, contradictions, near-duplicates, and unanchored rules:

```sh
specmem --agent billing dream --export-md .specmem/MEMORY.md
```

### `install-hooks`
Generate minimal, prompt-cache-safe hooks and `specmem-mcp` configuration:

```sh
specmem --agent billing install-hooks --harness claude-code --harness codex --harness antigravity --apply
```

### `export` & `import`
Export agent records as portable JSON, or preview/stage an import (dry-run by default; pass `--apply` to stage proposals):

```sh
specmem --agent billing export > backup.json
specmem --agent billing import backup.json --apply
```

### `index`
Build optional local vector indexes from accepted memories (requires vector extras — see [Optional Vector Retrieval](../retrieval.md)):

```sh
specmem --agent billing index
```
