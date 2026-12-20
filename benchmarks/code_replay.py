"""Small synthetic freshness smoke check. No model, provider or network."""

import json
import subprocess
import tempfile
import time
from pathlib import Path
from statistics import median

from specmem import RepositoryMemory

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / "project"
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for i in range(100):
        (root / f"module{i}.py").write_text(f"def price_{i}(): return 1\n")
    (root / "calls.py").write_text("".join(f"price_{i}()\n" for i in range(100)))
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    samples = []
    with RepositoryMemory(root, "example", home=Path(tmp) / "state") as m:
        for i in range(50):
            start = time.perf_counter()
            hit = m.search_code(f"price_{i}", limit=1)["items"][0]
            samples.append((time.perf_counter() - start) * 1000)
            assert hit["path"] == f"module{i}.py"
        m.remember("price_0 returns 1", files=["module0.py"])
        file = root / "module0.py"
        file.write_text("def price_0(): return 2\n")
        assert not m.recall("price_0").items
        assert "return 2" in m.search_code("price_0")["items"][0]["snippet"]
        file.unlink()
        assert all(h["path"] != file.name for h in m.search_code("price_0")["items"])
        assert not m.search_code("absent_symbol")["items"]
    print(
        json.dumps(
            dict(
                top1=50,
                queries=50,
                edit=True,
                deletion=True,
                abstention=True,
                median_ms=round(median(samples), 2),
                p95_ms=round(sorted(samples)[47], 2),
            )
        )
    )
