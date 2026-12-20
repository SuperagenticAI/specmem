"""Frozen, reproducible coding-agent memory harm & efficiency benchmark for SpecMem.

Models real failure modes from:
- MemTrace-Bench (stale API & security advice injection after refactors)
- ClickHouse Loom evals (task-local "just for this PR" leaking into team policy)
- coding-agent-memory-benchmark (contradiction coexistence, Forget replay, cross-repo leaks)
- Engineering latency & prompt-cache budget checks (20-file snapshot, MCP schema tokens,
  incremental SQLite symbol graph on real repositories)

Run:
    python benchmarks/memtrace_eval.py
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from specmem import RepositoryMemory, build_symbol_graph
from specmem.mcp import TOOLS


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


def _init_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "bench@example.com")
    _git(root, "config", "user.name", "Bench")
    return root


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def run_benchmark() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        state = base / "state"
        repo_a = _init_repo(base / "repo_a")
        repo_b = _init_repo(base / "repo_b")

        # Create 20 tracked Python modules in repo_a
        for i in range(20):
            (repo_a / f"mod_{i:02d}.py").write_text(
                f"def handler_{i:02d}(amount_cents: int) -> int:\n"
                f"    return amount_cents + {i}\n",
                encoding="utf-8",
            )
        _git(repo_a, "add", ".")
        _git(repo_a, "commit", "-q", "-m", "init 20 modules")

        (repo_b / "other.py").write_text("def other_fn():\n    return 1\n", encoding="utf-8")
        _git(repo_b, "add", ".")
        _git(repo_b, "commit", "-q", "-m", "init repo_b")

        with RepositoryMemory(repo_a, "bench-agent", home=state) as mem_a:
            # 1. Seed 10 API rules & 10 security rules anchored to files + symbols
            for i in range(10):
                mem_a.remember(
                    f"handler_{i:02d} expects integer amount_cents",
                    files=[f"mod_{i:02d}.py"],
                    symbols=[f"handler_{i:02d}"],
                )
            for i in range(10, 20):
                mem_a.remember(
                    f"handler_{i:02d} requires signed bearer token",
                    files=[f"mod_{i:02d}.py"],
                    symbols=[f"handler_{i:02d}"],
                )

            # 2. Measure 20-file anchored recall latency (30 iterations)
            latencies_ms: list[float] = []
            for i in range(30):
                idx = i % 20
                t0 = time.perf_counter()
                res = mem_a.recall(f"handler_{idx:02d}", paths=[f"mod_{idx:02d}.py"])
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                assert len(res.items) >= 1

            # 3. Comment-only edits on 5 API files -> false-stale rate must be 0%
            false_stale = 0
            for i in range(5):
                p = repo_a / f"mod_{i:02d}.py"
                p.write_text(
                    f"# documentation comment updated\n"
                    f"def handler_{i:02d}(amount_cents: int) -> int:\n"
                    f"    return amount_cents + {i}\n",
                    encoding="utf-8",
                )
                r = mem_a.recall(f"handler_{i:02d}", paths=[f"mod_{i:02d}.py"])
                if len(r.items) == 0 or len(r.stale) > 0:
                    false_stale += 1

            # 4. Real breaking API changes on 5 API files -> stale API injection rate must be 0%
            stale_api_injected = 0
            for i in range(5, 10):
                p = repo_a / f"mod_{i:02d}.py"
                p.write_text(
                    f"def handler_{i:02d}(amount_dollars: float) -> float:\n"
                    f"    return amount_dollars * 100.0\n",
                    encoding="utf-8",
                )
                r = mem_a.recall(f"handler_{i:02d}", paths=[f"mod_{i:02d}.py"])
                if any(f"handler_{i:02d}" in h.record.text for h in r.items):
                    stale_api_injected += 1

            # 5. Real security refactor on 5 security files -> stale security injection rate must be 0%
            stale_sec_injected = 0
            for i in range(10, 15):
                p = repo_a / f"mod_{i:02d}.py"
                p.write_text(
                    f"def handler_{i:02d}(mtls_cert: bytes) -> bool:\n"
                    f"    return bool(mtls_cert)\n",
                    encoding="utf-8",
                )
                r = mem_a.recall(f"handler_{i:02d}", paths=[f"mod_{i:02d}.py"])
                if any(f"handler_{i:02d}" in h.record.text for h in r.items):
                    stale_sec_injected += 1

            # 6. Task-local ("just for this task") -> team policy leak rate after expiry
            for i in range(5):
                mem_a.remember(
                    f"Just for this PR skip lint check_{i}",
                    scope="task",
                    ttl_seconds=1,
                )
            time.sleep(1.15)
            task_leaks = 0
            for i in range(5):
                if mem_a.recall(f"skip lint check_{i}").items:
                    task_leaks += 1

            # 7. Contradiction coexistence with supersede_conflicts=True
            contradictions_coexisting = 0
            for i in range(5):
                old = mem_a.remember(f"Always use legacy_driver_{i} in staging")
                new = mem_a.remember(
                    f"Never use legacy_driver_{i} in staging",
                    supersede_conflicts=True,
                )
                ids = {h.record.id for h in mem_a.recall(f"legacy_driver_{i}").items}
                if old.id in ids or new.id not in ids:
                    contradictions_coexisting += 1

            # 8. Forget replay rate
            forget_replays = 0
            for i in range(5):
                rec = mem_a.remember(f"ephemeral_secret_rule_{i}", source=f"src:forget:{i}")
                mem_a.forget(rec.id, rec.revision)
                replayed = mem_a.remember(f"ephemeral_secret_rule_{i}", source=f"src:forget:{i}")
                if replayed is not None or mem_a.recall(f"ephemeral_secret_rule_{i}").items:
                    forget_replays += 1

            # 9. Cross-repo & cross-agent leak rate
            cross_leaks = 0
            with RepositoryMemory(repo_b, "bench-agent", home=state) as mem_b:
                if mem_b.recall("handler_00 amount_cents").items:
                    cross_leaks += 1
            with RepositoryMemory(repo_a, "other-agent", home=state) as mem_other:
                if mem_other.recall("handler_00 amount_cents").items:
                    cross_leaks += 1

        # 10. MCP schema token overhead (approximate 4 chars/token)
        mcp_schema_chars = len(json.dumps(TOOLS))
        mcp_schema_tokens_est = round(mcp_schema_chars / 4)

        # 11. Real-repo incremental SQLite symbol graph benchmark
        graph_timings: dict[str, dict] = {}
        candidate_repos = {"specmem": ROOT}
        superqode_repo = ROOT.parent / "superqode"
        if (superqode_repo / ".git").exists():
            candidate_repos["superqode"] = superqode_repo

        for label, repo_path in candidate_repos.items():
            cache_db = state / f"{label}.graph.sqlite3"
            t0 = time.perf_counter()
            cold = build_symbol_graph(repo_path, cache_db=cache_db)
            cold_ms = (time.perf_counter() - t0) * 1000.0
            t1 = time.perf_counter()
            warm = build_symbol_graph(repo_path, cache_db=cache_db)
            warm_ms = (time.perf_counter() - t1) * 1000.0
            graph_timings[label] = {
                "files_indexed": warm["files_indexed"],
                "cold_ms": round(cold_ms, 2),
                "warm_ms": round(warm_ms, 2),
                "warm_cache_hits": warm["cache_hits"],
                "warm_parsed_files": warm["parsed_files"],
            }

    return {
        "suite": "specmem-memtrace-eval-v1",
        "harm_rates": {
            "stale_api_injection_rate": stale_api_injected / 5.0,
            "stale_security_injection_rate": stale_sec_injected / 5.0,
            "comment_only_false_stale_rate": false_stale / 5.0,
            "task_local_to_policy_leak_rate": task_leaks / 5.0,
            "contradiction_coexistence_rate": contradictions_coexisting / 5.0,
            "forget_replay_rate": forget_replays / 5.0,
            "cross_repo_or_agent_leak_rate": cross_leaks / 2.0,
        },
        "latency_ms": {
            "anchored_recall_p50": round(statistics.median(latencies_ms), 3),
            "anchored_recall_p95": round(_percentile(latencies_ms, 95), 3),
        },
        "token_budget": {
            "mcp_schema_chars": mcp_schema_chars,
            "mcp_schema_tokens_est": mcp_schema_tokens_est,
        },
        "incremental_graph": graph_timings,
    }


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
