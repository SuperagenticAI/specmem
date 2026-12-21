# Coding Agent Integrations

SpecMem lets you share **one repository-scoped memory** across **Claude Code**, **Codex**, **Antigravity**, and **Grok Build** without cloud sync, vendor lock-in, or prompt-cache thrashing.

---

## One-command hook & MCP setup

Run `install-hooks` inside your repository (dry-run by default; add `--apply` to write):

```sh
specmem --agent billing install-hooks \
  --harness claude-code \
  --harness codex \
  --harness antigravity \
  --apply
```

!!! tip "Prompt-cache-safe by design"
    SpecMem hooks do **not** dump tens of kilobytes of unpruned notes into every session start. They inject minimal recall instructions and expose targeted on-demand retrieval via CLI or `specmem-mcp`.

---

## Least-privilege MCP server (`specmem-mcp`)

For any MCP-compatible coding agent (**Claude Code**, **Codex**, **Antigravity**, **Grok Build**), run SpecMem's built-in stdio MCP server:

```sh
specmem-mcp --repo /absolute/path/to/repo --agent billing
```

### Example MCP JSON configuration

```json
{
  "mcpServers": {
    "specmem": {
      "command": "specmem-mcp",
      "args": [
        "--repo",
        "/absolute/path/to/repo",
        "--agent",
        "billing"
      ]
    }
  }
}
```

### Security boundaries of `specmem-mcp`
- **Allowed:** Recall verified memories, search live code/guidance, and stage new anchored or task-scoped proposals.
- **Blocked:** Cannot approve proposals, overwrite/correct existing records, call `forget`, or switch `--agent` / repository scopes.

---

## Sharing memory across harnesses

1. Keep the **same `--agent` name** (e.g., `billing` or `backend`) in Claude Code, Codex, Antigravity, and Grok Build.
2. SpecMem derives repository identity from the shared Git common directory — linked Git worktrees share memory, while separate clones remain isolated.
3. All records stay in your local SQLite database under `~/.local/share/specmem` (or `$SPECMEM_HOME`), never uploaded to third-party servers.
