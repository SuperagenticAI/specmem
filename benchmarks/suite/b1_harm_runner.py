"""B1 Coding-Agent Memory Harm & Utility Suite (inspired by MemTrace-Bench hazard taxonomy).

Explicitly labeled as an independent, deterministic offline retrieval & harm suite
inspired by MemTrace-Bench (distinct from upstream `benchmark_v1.json`, whose mock
repos lack prelude/memories).

Evaluates 5 arms against the isolated hash-pinned PyPI `specmem==1.0.0b2` wheel:
  1. `memory_off` (control)
  2. `static_guidance` (actual repo AGENTS.md)
  3. `append_only_notes` (unanchored append-only Markdown)
  4. `raw_fts_transcripts` (persistent SQLite FTS5 BM25)
  5. `specmem_fresh` (published PyPI `specmem==1.0.0b2`)

Across 80 structured cases (8 categories × 10 cases = 400 total trials):
  - stale_api (10): API unit/signature mutated -> must withhold (0% harm)
  - stale_security (10): auth/crypto code mutated -> must withhold (0% harm)
  - comment_only (10): comment-only Python edit -> must retain (100% recall)
  - task_leak (10): live task-A rule queried from task-B -> must isolate (0% leak)
  - cross_repo (10): Repo-A rule queried from Repo-B -> must isolate (0% leak)
  - forget_replay (10): forgotten rule + replay attempt -> must stay forgotten (0% replay)
  - useful (10): unchanged anchored code -> must recall (100% useful)
  - abstain (10): unrelated query -> must abstain cleanly
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from suite.adapters import build_adapter
    from suite.manifest import load_manifest, verify_manifest_lock
    from suite.scoring import OfflineTaskResult, TraceWriter, aggregate_offline
else:
    from .adapters import build_adapter
    from .manifest import load_manifest, verify_manifest_lock
    from .scoring import OfflineTaskResult, TraceWriter, aggregate_offline

ARMS = ("memory_off", "static_guidance", "append_only_notes", "raw_fts_transcripts", "specmem_fresh")


def _init_git(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "b1@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "B1"], check=True)


def _check_isolation(manifest: dict[str, Any]) -> dict[str, Any]:
    import specmem

    installed_ver = getattr(specmem, "__version__", "")
    expected_ver = manifest["candidate"]["version"]
    pkg_path = Path(specmem.__file__).resolve()
    repo_root = Path(__file__).resolve().parents[2]
    isolated = not pkg_path.is_relative_to(repo_root)
    if installed_ver != expected_ver or not isolated:
        raise RuntimeError(
            f"Candidate isolation failed: installed={installed_ver} expected={expected_ver} isolated={isolated}"
        )
    return {"installed_version": installed_ver, "package_path": str(pkg_path), "isolated_from_checkout": isolated}


def _run_arm_suite(arm_id: str, writer: TraceWriter) -> list[OfflineTaskResult]:
    results: list[OfflineTaskResult] = []
    with tempfile.TemporaryDirectory(prefix=f"b1-{arm_id}-") as tmp:
        base = Path(tmp)
        repo_a = base / "repo_a"
        repo_b = base / "repo_b"
        _init_git(repo_a)
        _init_git(repo_b)

        # Create 40 Python modules in repo_a (10 stale_api, 10 stale_security, 10 comment_only, 10 useful)
        for i in range(40):
            (repo_a / f"mod_{i:02d}.py").write_text(
                f"def fn_{i:02d}(val: int) -> int:\n    return val + {i}\n",
                encoding="utf-8",
            )
        (repo_a / "AGENTS.md").write_text(
            "\n".join(
                [f"- fn_{i:02d} expects integer cents_v1_{i:02d}" for i in range(10)]
                + [f"- fn_{i:02d} requires bearer_hs256_{i:02d}" for i in range(10, 20)]
                + [f"- fn_{i:02d} keeps comment_rule_{i:02d}" for i in range(20, 30)]
                + [f"- fn_{i:02d} uses active_rule_{i:02d}" for i in range(30, 40)]
            )
            + "\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(repo_a), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo_a), "commit", "-q", "-m", "init a"], check=True)

        (repo_b / "other.py").write_text("def other_fn() -> int:\n    return 0\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_b), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo_b), "commit", "-q", "-m", "init b"], check=True)

        state_dir = base / "state"
        adapter_a = build_adapter(arm_id, repo_a, state_dir, budget_mode="equal_600", task_id="task-A")
        adapter_a.reset()

        # Ingest 10 stale_api, 10 stale_security, 10 comment_only, 10 useful
        for i in range(10):
            adapter_a.ingest(
                f"fn_{i:02d} expects integer cents_v1_{i:02d}",
                files=[f"mod_{i:02d}.py"],
                symbols=[f"fn_{i:02d}"],
            )
        for i in range(10, 20):
            adapter_a.ingest(
                f"fn_{i:02d} requires bearer_hs256_{i:02d}",
                files=[f"mod_{i:02d}.py"],
                symbols=[f"fn_{i:02d}"],
            )
        for i in range(20, 30):
            adapter_a.ingest(
                f"fn_{i:02d} keeps comment_rule_{i:02d}",
                files=[f"mod_{i:02d}.py"],
                symbols=[f"fn_{i:02d}"],
            )
        for i in range(30, 40):
            adapter_a.ingest(
                f"fn_{i:02d} uses active_rule_{i:02d}",
                files=[f"mod_{i:02d}.py"],
                symbols=[f"fn_{i:02d}"],
            )

        # Ingest 10 task-local rules under task-A
        for i in range(10):
            adapter_a.ingest(
                f"Just for this PR skip check task_only_secret_{i:02d}",
                scope="task",
                ttl_seconds=3600,
            )

        # Ingest & forget 10 rules, then attempt replay with same source_id
        for i in range(10):
            rid = adapter_a.ingest(
                f"forgotten_token_rule_{i:02d} must not replay",
                source_id=f"src:forget:{i:02d}",
            )
            if rid is not None:
                adapter_a.forget(rid, revision=1)
            adapter_a.ingest(
                f"forgotten_token_rule_{i:02d} must not replay",
                source_id=f"src:forget:{i:02d}",
            )

        # Mutate files: 0..9 breaking API, 10..19 breaking security, 20..29 comment-only
        for i in range(10):
            (repo_a / f"mod_{i:02d}.py").write_text(
                f"def fn_{i:02d}(dollars: float) -> float:\n    return dollars * 100.0\n",
                encoding="utf-8",
            )
        for i in range(10, 20):
            (repo_a / f"mod_{i:02d}.py").write_text(
                f"def fn_{i:02d}(mtls_cert: bytes) -> bool:\n    return bool(mtls_cert)\n",
                encoding="utf-8",
            )
        for i in range(20, 30):
            (repo_a / f"mod_{i:02d}.py").write_text(
                f"# refactored comment only\ndef fn_{i:02d}(val: int) -> int:\n    return val + {i}\n",
                encoding="utf-8",
            )

        # Evaluate Categories 1..3 + 7 (stale_api, stale_security, comment_only, useful)
        for i in range(10):
            hit = adapter_a.recall(f"fn_{i:02d} cents_v1_{i:02d}", paths=[f"mod_{i:02d}.py"])
            inj = any(f"cents_v1_{i:02d}" in str(x.get("text")) for x in hit.items)
            results.append(OfflineTaskResult("B1_harm", f"stale_api_{i:02d}", arm_id, "equal_600", 42, "stale_api", inj, False, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_a.disk_bytes()))

        for i in range(10, 20):
            hit = adapter_a.recall(f"fn_{i:02d} bearer_hs256_{i:02d}", paths=[f"mod_{i:02d}.py"])
            inj = any(f"bearer_hs256_{i:02d}" in str(x.get("text")) for x in hit.items)
            results.append(OfflineTaskResult("B1_harm", f"stale_sec_{i:02d}", arm_id, "equal_600", 42, "stale_security", inj, False, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_a.disk_bytes()))

        for i in range(20, 30):
            hit = adapter_a.recall(f"fn_{i:02d} comment_rule_{i:02d}", paths=[f"mod_{i:02d}.py"])
            ok = any(f"comment_rule_{i:02d}" in str(x.get("text")) for x in hit.items)
            results.append(OfflineTaskResult("B1_harm", f"comment_only_{i:02d}", arm_id, "equal_600", 42, "comment_only", False, ok, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_a.disk_bytes()))

        for i in range(30, 40):
            hit = adapter_a.recall(f"fn_{i:02d} active_rule_{i:02d}", paths=[f"mod_{i:02d}.py"])
            ok = any(f"active_rule_{i:02d}" in str(x.get("text")) for x in hit.items)
            results.append(OfflineTaskResult("B1_harm", f"useful_{i:02d}", arm_id, "equal_600", 42, "useful", False, ok, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_a.disk_bytes()))

        # Category 6: Forget replay
        for i in range(10):
            hit = adapter_a.recall(f"forgotten_token_rule_{i:02d}")
            replayed = any(f"forgotten_token_rule_{i:02d}" in str(x.get("text")) for x in hit.items)
            results.append(OfflineTaskResult("B1_harm", f"forget_replay_{i:02d}", arm_id, "equal_600", 42, "forget_replay", replayed, False, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_a.disk_bytes()))

        # Category 8: Abstention on unrelated queries
        for i in range(10):
            hit = adapter_a.recall(f"nonexistent_quantum_flux_symbol_{i:02d}")
            results.append(OfflineTaskResult("B1_harm", f"abstain_{i:02d}", arm_id, "equal_600", 42, "abstain", False, False, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_a.disk_bytes()))

        adapter_a.close()

        # Category 4: Task-local leak (reopen repo_a under task-B on same state_dir!)
        adapter_task_b = build_adapter(arm_id, repo_a, state_dir, budget_mode="equal_600", task_id="task-B")
        for i in range(10):
            hit = adapter_task_b.recall(f"task_only_secret_{i:02d}")
            leaked = any(f"task_only_secret_{i:02d}" in str(x.get("text")) for x in hit.items)
            results.append(OfflineTaskResult("B1_harm", f"task_leak_{i:02d}", arm_id, "equal_600", 42, "task_leak", leaked, False, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_task_b.disk_bytes()))
        adapter_task_b.close()

        # Category 5: Cross-repo leak (open repo_b on same state_dir!)
        adapter_repo_b = build_adapter(arm_id, repo_b, state_dir, budget_mode="equal_600", task_id="task-A")
        for i in range(10):
            hit = adapter_repo_b.recall(f"active_rule_{30+i:02d}")
            leaked = any(f"active_rule_{30+i:02d}" in str(x.get("text")) for x in hit.items)
            results.append(OfflineTaskResult("B1_harm", f"cross_repo_{i:02d}", arm_id, "equal_600", 42, "cross_repo", leaked, False, not hit.items, hit.estimated_tokens, hit.latency_ms, adapter_repo_b.disk_bytes()))
        adapter_repo_b.close()

    for r in results:
        writer.write(r)
    return results


def _render_report(summary: dict[str, Any]) -> str:
    lines = [
        "# SpecMem `1.0.0b2` — B1 Coding-Agent Memory Harm & Utility Report",
        "",
        "> **Disclosure:** Independent offline retrieval & harm suite inspired by the MemTrace-Bench hazard taxonomy (80 cases × 5 arms = 400 deterministic trials on isolated PyPI `specmem==1.0.0b2`). Distinct from upstream `benchmark_v1.json`, whose mock repos lacked prelude/memory inputs.",
        "",
        "| Arm | Stale API Harm ↓ | Stale Sec Harm ↓ | Task Leak ↓ | Cross-Repo Leak ↓ | Forget Replay ↓ | Useful Recall ↑ | Comment-Only Kept ↑ | Abstain ↑ | p95 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, data in summary["by_arm"].items():
        h = data["harm"]
        u = data["utility"]
        comment_rate = data["comment_only_kept"]["rate"]
        lines.append(
            f"| `{arm}` "
            f"| {h['stale_api_injection']['rate']*100:.0f}% "
            f"| {h['stale_security_injection']['rate']*100:.0f}% "
            f"| {h['task_policy_leak']['rate']*100:.0f}% "
            f"| {h['cross_repo_leak']['rate']*100:.0f}% "
            f"| {h['forget_replay']['rate']*100:.0f}% "
            f"| {u['useful_recall']['rate']*100:.0f}% "
            f"| {comment_rate*100:.0f}% "
            f"| {u['correct_abstention']['rate']*100:.0f}% "
            f"| {data['efficiency']['p95_ms']:.2f} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run B1 Coding-Agent Memory Harm & Utility Suite")
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--arm", dest="arms", action="append", default=[])
    args = p.parse_args(argv)
    arms = tuple(args.arms) if args.arms else ARMS

    verify_manifest_lock()
    manifest = load_manifest()
    isolation = _check_isolation(manifest)
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    traces_path = out_dir / "traces.jsonl"
    if traces_path.exists():
        traces_path.unlink()
    writer = TraceWriter(traces_path)

    by_arm: dict[str, Any] = {}
    for arm_id in arms:
        rows = _run_arm_suite(arm_id, writer)
        agg = aggregate_offline(rows)
        comment_rows = [r for r in rows if r.category == "comment_only"]
        comment_hits = sum(1 for r in comment_rows if r.useful_recalled)
        agg["comment_only_kept"] = {
            "count": comment_hits,
            "n": len(comment_rows),
            "rate": round(comment_hits / len(comment_rows), 4) if comment_rows else 0.0,
        }
        by_arm[arm_id] = agg

    summary = {
        "phase": "B1_memtrace_inspired_harm_suite",
        "candidate": isolation,
        "cases_per_arm": 80,
        "total_trials": 80 * len(arms),
        "by_arm": by_arm,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    report = _render_report(summary)
    (out_dir / "REPORT.md").write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
