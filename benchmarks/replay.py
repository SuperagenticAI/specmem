"""Deterministic, offline smoke cases. Ground truth stays outside memory."""

import json
import platform
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

from specmem import RepositoryMemory


def replay():
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "sample"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        state = Path(tmp) / "state"
        path = repo / "handler.py"
        path.write_text("def lookupSku(): return 1")
        with RepositoryMemory(repo, "alpha", home=state) as writer:
            for i in range(500):
                writer.remember(
                    f"Route retryWorker_{i:04} to queue {i % 9}",
                    session="first",
                    provider="fixture",
                )
            writer.remember("lookupSku returns one", files=["handler.py"], session="second")
        with RepositoryMemory(repo, "beta", home=state) as other:
            other.remember("lookupSku private beta rule", session="third")
        with RepositoryMemory(repo, "alpha", home=state) as reader:
            top1 = 0
            wrong_owner = 0
            latencies = []
            for i in range(0, 500, 10):
                token = f"retryWorker_{i:04}"
                begin = time.perf_counter()
                hits = reader.recall(token, limit=3).items
                latencies.append((time.perf_counter() - begin) * 1000)
                top1 += int(bool(hits) and token in hits[0].record.text)
                wrong_owner += sum(h.record.owner_id != "alpha" for h in hits)
            before = reader.recall("lookupSku")
            wrong_owner += sum(h.record.owner_id != "alpha" for h in before.items)
            path.write_text("def lookupSku(): return 2")
            after = reader.recall("lookupSku")
            ordered = sorted(latencies)
            return dict(
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                machine=platform.machine(),
                system=platform.system(),
                queries=len(ordered),
                top1=top1,
                wrong_owner=wrong_owner,
                current_found=any("returns one" in h.record.text for h in before.items),
                obsolete_returned=any("returns one" in h.record.text for h in after.items),
                p50_ms=round(ordered[24], 3),
                p95_ms=round(ordered[47], 3),
            )


if __name__ == "__main__":
    print(json.dumps(replay(), indent=2))
