# Installation

SpecMem 1.0 runs on **Python 3.11+**, **Git**, and **SQLite** (built into Python) with **zero third-party runtime dependencies** on macOS, Linux, and WSL.

---

## 1. One-line `curl` installer (Recommended)

Install `specmem` and `specmem-mcp` globally in an isolated tool environment without `sudo`:

```sh
curl -fsSL https://super-agentic.ai/specmem/install.sh | sh
```

The installer automatically installs [`uv`](https://docs.astral.sh/uv/) if missing, installs `specmem` into an isolated environment, and verifies `specmem --version`.

### Installer options

```sh
# Pin a specific version
SPECMEM_VERSION=1.0.0 curl -fsSL https://super-agentic.ai/specmem/install.sh | sh

# Include optional local embeddings + vector backend
SPECMEM_EXTRAS="embeddings,lancedb" curl -fsSL https://super-agentic.ai/specmem/install.sh | sh

# Stream verbose installer output
SPECMEM_INSTALL_VERBOSE=1 curl -fsSL https://super-agentic.ai/specmem/install.sh | sh
```

---

## 2. Install directly with `uv`

=== "Global CLI tool"

    ```sh
    uv tool install specmem==1.0.0
    ```

=== "Add to a Python project"

    ```sh
    uv add specmem
    ```

=== "Run ephemerally with uvx"

    ```sh
    uvx --from 'specmem==1.0.0' specmem --version
    ```

---

## 3. Optional vector retrieval extras

The default installation uses SQLite + FTS5 + BM25 + deterministic RRF and needs no extra packages. If you want optional local semantic search, install one of the extras:

| Extra | Command | Description |
| --- | --- | --- |
| `embeddings` | `uv tool install 'specmem[embeddings]'` | Local `sentence-transformers` + flat disk vector index |
| `lancedb` | `uv tool install 'specmem[embeddings,lancedb]'` | Optional LanceDB local disk vector index |
| `chroma` | `uv tool install 'specmem[embeddings,chroma]'` | Optional ChromaDB embedded vector index |
| `qdrant` | `uv tool install 'specmem[embeddings,qdrant]'` | Optional Qdrant vector index |
| `agentvectordb` | `uv tool install 'specmem[embeddings,agentvectordb]'` | Optional AgentVectorDB index |

See [Optional Vector Retrieval](../retrieval.md) for configuration details.

---

## 4. Storage location (`SPECMEM_HOME`)

By default, SpecMem stores SQLite databases under `~/.local/share/specmem` (outside your Git working tree so nothing untracked clutters `git status`).

Override the directory anytime with `SPECMEM_HOME`:

```sh
export SPECMEM_HOME="$HOME/.specmem"
specmem --agent billing list
```

---

## 5. Verify installation

```sh
specmem --version
specmem --help
specmem-mcp --help
```
