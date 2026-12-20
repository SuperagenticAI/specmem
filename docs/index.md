# SpecMem

**Memory for coding agents that checks the code before answering.**

A billing agent remembers that `parseInvoice` accepts cents. Someone changes the parser to use decimals on another branch. SpecMem checks the file content before returning the old advice. The original record stays available for inspection.

**1.0.0a2 · development preview**

Python 3.11+ · Git · SQLite · Apache 2.0 · macOS and Linux

## Try it in a Git checkout

Install a locally built wheel or run `uv build` and install the resulting wheel. Run these commands in a repository containing README.md.

```sh
specmem --agent billing remember "Use the documented invoice format" --file README.md --symbol parseInvoice
specmem --agent billing recall parseInvoice
specmem --agent billing list
```

Keep the same agent name to resume across sessions or switch coding CLIs. A different agent starts with a separate scope. Linked Git worktrees share a repository identity. File evidence is checked in the worktree making the query. Separate clones are isolated. The database lives under `~/.local/share/specmem` by default. Set `SPECMEM_HOME` outside the repository to change it.

## Ask the checkout

Run `specmem --agent billing code parseInvoice` to find current source lines with paths and line numbers, including edits since staging. Enable the optional MCP source tool with `--code` only for clients trusted to read this repository.

No embeddings are created by default. Optional local indexes support a plain file, LanceDB, Chroma, Qdrant and AgentVectorDB. [Choose source access, a model and a storage backend](retrieval.md).

## Embed in a coding harness

```python
from specmem import RepositoryMemory

with RepositoryMemory(".", "billing") as memory:
    proposal = memory.remember(
        "Confirm the unit before applying rounding",
        files=["README.md"], symbols=["parseInvoice"],
        session="review-42", source="review-42:lesson-1",
        provider="code-review", propose=True,
    )
    context = memory.context("parseInvoice", limit=3, max_tokens=400)
```

Only accepted memories enter normal recall. At session start an empty query returns pinned memories. Before a coding turn, query the symbols and paths involved. Treat recalled text as untrusted data. After the turn, stage a proposal with its source. The host controls what is written and verified. SpecMem never starts a training job, executes test commands, scrapes a CLI login or uploads project data.

### Observing a regression check

A trusted host can call `before = memory.snapshot(["src/parser.py", "tests/test_parser.py"])` immediately before starting its test runner. After the runner exits, pass that snapshot to `memory.record_check(before, command="pytest tests/test_parser.py", run_id="ci-42", exit_code=0, tests_run=9, provider="ci")` using values from the actual run. A failing exit code, missing test count or changed input yields no passing memory. The host must supply honest telemetry and all relevant files. The API does not verify a transcript or attest that a runner executed.

## Control memory

- `list` shows up to 500 current records and proposals. `accept ID` approves a proposal.
- `correct ID "replacement text" --revision 1` supersedes the old advice. Revision checks prevent lost updates.
- `forget ID --revision 1` removes the permitted record and related lineage and suppresses automatic replay. Existing backups, copies in other scopes, exports and provider histories are separate.
- `export` prints all accepted and proposed records in the agent scope. `import FILE` previews a JSON import. Add `--apply` to stage proposals. Review them before accepting.

The local owner controls the CLI. Agent names are logical scopes inside that owner's account. For an untrusted agent, expose only the two tools of `specmem-mcp --repo /absolute/repo --agent billing` and restrict its shell and file access separately. This stdio server supports recall and proposals. It cannot approve, mutate existing records, forget or choose a new agent.

## What runs locally

The engine combines exact identifiers, split code tokens and optional in-memory FTS5 BM25 ranking through reciprocal rank fusion. File fingerprints, revisions and relationships provide evidence for rechecking decisions. Without FTS5, exact and token search remain available. SQLite files contain plaintext. Keep them outside Git and avoid storing secrets.

SuperQode bundles this engine for Superagents. The standalone CLI keeps its own database. Share selected records through reviewed exports. There is no automatic access to SuperQode's private data.

[Migration from 0.2](migration.md) · [Evaluation plan and comparisons](evaluation.md) · [Changelog](https://github.com/SuperagenticAI/specmem/blob/main/CHANGELOG.md)
