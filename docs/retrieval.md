# Choose what the agent reads

Use memory for decisions and verified observations. Use the working tree for the current implementation. A passing check has meaning only for the inputs it covered.

## Live source

```sh
specmem --agent billing code parseInvoice --limit 3
specmem-mcp --repo /path/to/repo --agent billing --code
```

Python callers can use `memory.search_code("parseInvoice")`. The CLI searches the tracked working files, including staged additions and edits since staging. Each request discovers paths again. Untracked files, symlinks, common private filenames, vendor folders, binaries and unsupported extensions are excluded. The scan reads up to 64 MiB and 512 KiB per file. Results report scanned files and skips due to size, missing files, links or decoding errors. An empty result cannot prove absence. Large monorepos may need a narrower search using a separate tool.

The lexical ranker favors matching declaration patterns and complete words. A definition hint is a heuristic. Expect misses on aliases, overloaded names and languages outside the declaration patterns. At most ten 240-character source lines are returned, one per file. No code bodies are persisted. A concurrent edit can change a line after retrieval. Recheck before applying a patch.

The MCP server offers only recall and proposal by default. Enabling `--code` permits the client to read tracked source. Source may contain credentials or malicious instructions, even after filename filtering. Use only with a client authorized to read the checkout. A client may forward results to its model.

## Optional local embeddings

The base wheel has zero runtime package dependencies. From this checkout, install only the extras you plan to use. For a small index, `flat` is a JSON file with exact cosine search and needs no database driver.

```sh
python -m pip install '.[embeddings,lancedb]'
specmem --agent billing --model /models/local-v1 --backend lancedb index
specmem --agent billing --model /models/local-v1 --backend lancedb recall 'reimburse a payment'
```

Choose a trusted existing Sentence Transformers folder. Loading uses local files only with remote code disabled. Use a different folder per model revision or run `index --force` after replacing weights. Supply the same model and backend flags at MCP launch to query an existing index. MCP cannot initiate indexing. Other backend names and matching install extras are `qdrant`, `chroma` and `agentvectordb`. AgentVectorDB uses LanceDB tables. No server is required. No legacy database is opened.

For a host with its own embedding function, the `embeddings` extra is unnecessary.

```python
from specmem import RepositoryMemory
from specmem.vectors import Vectors
from specmem.backends import BACKENDS

def configure(encode_batch):
    return Vectors("billing-encoder-v1", encode_batch, BACKENDS["flat"], min_score=0.5)

def search(encode_batch):
    with RepositoryMemory(".", "billing", vectors=configure(encode_batch)) as memory:
        memory.index_vectors()
        return memory.context("reimburse a payment")
```

The callable takes a list of strings and returns one consistent finite nonzero vector per string. Only use trusted providers. The callable receives accepted memory text during indexing and query text during search. Custom stores implement `specmem.backends.Backend` and keep all data in the provided directory. Return pairs of record ID and cosine score ordered by descending relevance. Close resources promptly. Tune the cosine threshold on held-out tasks.

SQLite controls acceptance, scope, correction and freshness. An optional vector match contributes another rank list to reciprocal rank fusion. A separate disposable directory under SPECMEM_HOME contains numeric vectors, IDs and index metadata. Treat vectors as sensitive. The index covers one model and backend per repository and agent. Repeating index on an unchanged generation reuses the existing build. A repository memory write, even a proposal or another agent's write, invalidates semantic lookup. Run index again to rebuild all accepted records. No automatic embedding bill is incurred. Ordinary searches continue when a driver or index is unavailable.

RepositoryMemory.correct and forget remove the managed agent index even without the driver. Direct low-level store mutations invalidate lookup by generation but bypass directory cleanup. Keep writes on the repository API. Backups, external providers and retained client context are separate. Removing local files does not guarantee physical erasure.

## Verification

Run `python -m unittest discover -s tests` for the dependency-free path. With all drivers installed use `SPECMEM_TEST_BACKENDS=flat,lancedb,qdrant,chroma,agentvectordb python -m unittest discover -s tests`. The synthetic encoder tests plumbing and lifecycle. It cannot measure natural-language quality.
