# SpecMem Core

Development preview of the storage engine for coding agents. This package uses only Python and SQLite. It can coexist with the legacy specmem package. It does not open or migrate vector databases.

Use a separate database per repository. Supply scope and owner IDs from your application's authorization layer. Keep a single live writer per database and reopen after another process changes the database to refresh the in-memory search index.

```python
from specmem_core import SpecMemStore

with SpecMemStore("memory.sqlite3", repo_id="checkout-1") as store:
    store.remember("Run pytest tests/payments", scope="agent", owner_id="atlas",
                   source_key="setup-1")
    hits = store.recall("payments", allowed_scopes=[("agent", "atlas")])
    print([hit.record.text for hit in hits.items])
```

Run `uv build` in this directory. Install the wheel in a clean environment and run `python -m unittest discover -s tests`. The optional `python benchmark.py` script runs a synthetic local smoke benchmark with no provider calls. It measures identifier lookup and ownership isolation, not general coding quality.
