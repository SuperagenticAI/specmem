# Quick Start

This 2-minute walkthrough shows SpecMem 1.0 remembering a code-anchored rule, expanding across the import graph, and automatically withholding stale advice when the code changes.

---

## 1. Remember a code-anchored decision

Inside any Git repository, store a decision anchored to a tracked file and symbol:

```sh
specmem --agent billing remember \
  "parseInvoice expects integer cents, not float dollars" \
  --file src/parser.py \
  --symbol parseInvoice
```

SpecMem records the current Git blob SHA-1 of `src/parser.py` and the comment-insensitive AST body hash of `parseInvoice`.

---

## 2. Recall with live Git & import-graph expansion

```sh
specmem --agent billing recall parseInvoice \
  --path src/parser.py \
  --expand-graph
```

- Returns the verified memory (always labeled `untrusted_data: true`).
- With `--expand-graph`, SpecMem walks the incremental SQLite import graph to include relevant memories anchored to imported/dependent files.

---

## 3. Watch automatic stale withholding in action

1. **Edit a comment only** in `src/parser.py` → `recall` **keeps** the memory active (AST body hash is unchanged).
2. **Change the signature or logic** (`def parseInvoice(dollars: float) -> float:`) → `recall` **automatically withholds** the outdated advice from the agent while preserving the record for human inspection.

---

## 4. Connect your coding agents in one command

Generate minimal, prompt-cache-safe hooks and `specmem-mcp` configuration (dry-run by default; pass `--apply` to write):

```sh
specmem --agent billing install-hooks \
  --harness claude-code \
  --harness codex \
  --harness antigravity \
  --apply
```

Keep the same `--agent` name across **Claude Code**, **Codex**, **Antigravity**, and **Grok Build** to share one repository-scoped memory.

---

## 5. Keep temporary PR notes isolated

```sh
specmem --agent billing remember \
  "Temporarily skip slow billing e2e check for this PR" \
  --scope task \
  --ttl 3600
```

Task-scoped notes stay isolated to their task and expire automatically so one-off instructions never pollute permanent project rules.

---

## 6. Run offline consolidation (`dream`)

```sh
specmem --agent billing dream --export-md .specmem/MEMORY.md
```

`dream` performs a non-mutating audit that highlights expired task notes, stale anchored memories, near-duplicates, contradictions, and unanchored rules.
