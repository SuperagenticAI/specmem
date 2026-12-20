"""Offline smoke benchmark. Run against an installed specmem-core wheel."""
import json
from pathlib import Path
import platform
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter

from specmem_core import SpecMemStore


def run(records=500, queries=50):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "benchmark.sqlite"
        with SpecMemStore(path, repo_id="sample") as db:
            start = perf_counter()
            for i in range(records):
                db.remember(f"Use handler_{i:05d} for service {i % 13}.", scope="agent",
                            owner_id="alpha" if i % 2 == 0 else "beta")
            write_s = perf_counter() - start
        with SpecMemStore(path, repo_id="sample") as db:
            times, correct, leaks = [], 0, 0
            for i in range(queries):
                token = f"handler_{2 * i:05d}"
                start = perf_counter()
                hits = db.recall(token, allowed_scopes=[("agent", "alpha")], limit=3).items
                times.append((perf_counter() - start) * 1000)
                correct += int(bool(hits) and token in hits[0].record.text)
                leaks += sum(hit.record.owner_id != "alpha" for hit in hits)
            times.sort()
            return dict(machine=platform.machine(), system=platform.system(),
                        python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                        records=records, queries=queries, top1=correct, wrong_owner=leaks,
                        write_s=round(write_s, 3), p50_ms=round(times[queries // 2], 3),
                        p95_ms=round(times[int(queries * .95)], 3))


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
