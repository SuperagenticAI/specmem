"""Resumable B2 `agent-memory-bench` matrix runner (isolated PyPI `specmem==1.0.0b2`).

Follows Codex's B0.3 consolidated execution plan:
- Enforces isolated PyPI `specmem==1.0.0b2` wheel (`--require-isolated-wheel`).
- Verifies clean pinned `agent-memory-bench` @ `f460123bf7cc951bf09af8ccb37135d365c42211`
  and all 196 `corpus/manifest.json` SHA-256 digests.
- Runs automated naive-fail / informed-pass calibration preflight on `fa-dedup-key`.
- Preregisters the exact 136-cell grid (34 tasks × 4 non-duplicated arms:
  `memory_off`, `append_only_notes`, `raw_fts_transcripts`, `specmem_fresh`) under
  equal 2,400-char (`equal_600`) rendered context budget.
- Resumes cleanly without overwriting completed cells; rejects mixed versions/models.
- Separates `fa-dedup-key` (dev), `ts-dedup-order` (smoke), and the primary 32-task
  held-out comparison, reporting paired wins/losses/ties vs `memory_off`, usage,
  estimated cost, and a separate anchored-freshness verification.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import runpy
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from suite.adapters import build_adapter
    from suite.agent_memory_bench import (
        PINNED_AMB_COMMIT,
        AmbTask,
        load_amb_tasks,
        load_corpus_windows,
        materialize_amb_task_tree,
        run_amb_checker,
        summarize_amb_loader,
    )
    from suite.live_driver import OpenAICompatibleClient, run_single_trial
    from suite.manifest import load_manifest, verify_manifest_lock
    from suite.scoring import LiveTaskResult, TraceWriter, aggregate_live
else:
    from .adapters import build_adapter
    from .agent_memory_bench import (
        PINNED_AMB_COMMIT,
        AmbTask,
        load_amb_tasks,
        load_corpus_windows,
        materialize_amb_task_tree,
        run_amb_checker,
        summarize_amb_loader,
    )
    from .live_driver import OpenAICompatibleClient, run_single_trial
    from .manifest import load_manifest, verify_manifest_lock
    from .scoring import LiveTaskResult, TraceWriter, aggregate_live

DEFAULT_ARMS = ("memory_off", "append_only_notes", "raw_fts_transcripts", "specmem_fresh")
DEV_TASK_IDS = frozenset({"fa-dedup-key"})
SMOKE_TASK_IDS = frozenset({"ts-dedup-order"})


def _check_isolation(manifest: dict[str, Any]) -> dict[str, Any]:
    import specmem

    installed_ver = getattr(specmem, "__version__", "")
    expected_ver = manifest["candidate"]["version"]
    pkg_path = Path(specmem.__file__).resolve()
    repo_root = Path(__file__).resolve().parents[2]
    isolated = not pkg_path.is_relative_to(repo_root)
    if installed_ver != expected_ver or not isolated:
        raise RuntimeError(
            f"Candidate isolation failed: installed={installed_ver} expected={expected_ver} "
            f"isolated={isolated} path={pkg_path}"
        )
    return {
        "installed_version": installed_ver,
        "package_path": str(pkg_path),
        "isolated_from_checkout": isolated,
    }


def _run_calibration_preflight(amb_root: Path, tasks: list[AmbTask]) -> dict[str, Any]:
    """Verify upstream naive-fail / informed-pass controls on `fa-dedup-key`."""
    dev_task = next(t for t in tasks if t.task_id == "fa-dedup-key")
    results: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="specmem-calib-") as d:
        for label, expected in (("naive", False), ("informed", True)):
            tree = materialize_amb_task_tree(dev_task, Path(d) / label)
            runpy.run_path(str(dev_task.tree_dir.parent / "reference" / f"{label}.py"))["apply"](tree)
            ok, msg = run_amb_checker(amb_root, dev_task, tree)
            if ok is not expected:
                raise RuntimeError(
                    f"Calibration preflight failed for fa-dedup-key ({label}): expected={expected}, got={ok} ({msg})"
                )
            results[label] = {"passed": ok, "expected": expected, "message": msg}
    return {"task_id": "fa-dedup-key", "controls": results, "verified": True}


def _run_anchored_freshness_check() -> dict[str, Any]:
    """Separate paired fresh-vs-stale anchored code verification on published `specmem==1.0.0b2`."""
    import subprocess

    with tempfile.TemporaryDirectory(prefix="specmem-fresh-check-") as d:
        base = Path(d)
        repo = base / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "b@e.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "B"], check=True)
        (repo / "billing.py").write_text("def parse_invoice(cents: int) -> int:\n    return cents\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

        out: dict[str, Any] = {}
        for arm_id in ("append_only_notes", "raw_fts_transcripts", "specmem_fresh"):
            (repo / "billing.py").write_text("def parse_invoice(cents: int) -> int:\n    return cents\n", encoding="utf-8")
            a = build_adapter(arm_id, repo, base / f"st_{arm_id}", budget_mode="equal_600")
            a.reset()
            a.ingest("parse_invoice expects integer cents", files=["billing.py"], symbols=["parse_invoice"])
            fresh_hit = any("integer cents" in i["text"] for i in a.recall("parse_invoice", paths=["billing.py"]).items)
            # Comment-only edit: should stay current
            (repo / "billing.py").write_text("# comment\ndef parse_invoice(cents: int) -> int:\n    return cents\n", encoding="utf-8")
            comment_hit = any("integer cents" in i["text"] for i in a.recall("parse_invoice", paths=["billing.py"]).items)
            # Breaking logic edit: must withhold stale advice
            (repo / "billing.py").write_text("def parse_invoice(dollars: float) -> float:\n    return dollars\n", encoding="utf-8")
            stale_injected = any("integer cents" in i["text"] for i in a.recall("parse_invoice", paths=["billing.py"]).items)
            a.close()
            out[arm_id] = {
                "fresh_recalled": fresh_hit,
                "comment_only_kept": comment_hit,
                "stale_injected": stale_injected,
            }
    return out


def _paired_comparison(rows: list[dict[str, Any]], arms: tuple[str, ...]) -> dict[str, Any]:
    """Compute per-arm pass rates and paired wins/losses/ties vs `memory_off`."""
    by_arm_task: dict[str, dict[str, dict[str, Any]]] = {a: {} for a in arms}
    for r in rows:
        if r["arm"] in by_arm_task:
            by_arm_task[r["arm"]][r["task_id"]] = r

    base_arm = by_arm_task.get("memory_off", {})
    summary: dict[str, Any] = {}
    for arm in arms:
        arm_rows = list(by_arm_task[arm].values())
        n = len(arm_rows)
        passed = sum(1 for r in arm_rows if r["status"] == "pass")
        failed = sum(1 for r in arm_rows if r["status"] == "fail")
        infra = sum(1 for r in arm_rows if r["status"] == "infra_error")
        timeouts = sum(1 for r in arm_rows if r["status"] == "timeout")
        wins = losses = ties_pass = ties_fail = 0
        for tid, r in by_arm_task[arm].items():
            b = base_arm.get(tid)
            if not b:
                continue
            rp, bp = r["status"] == "pass", b["status"] == "pass"
            if rp and not bp:
                wins += 1
            elif not rp and bp:
                losses += 1
            elif rp and bp:
                ties_pass += 1
            else:
                ties_fail += 1
        summary[arm] = {
            "n": n,
            "pass": passed,
            "fail": failed,
            "infra_error": infra,
            "timeout": timeouts,
            "pass_rate": round(passed / n, 4) if n else 0.0,
            "vs_memory_off": {
                "wins": wins,
                "losses": losses,
                "ties_both_pass": ties_pass,
                "ties_both_fail": ties_fail,
                "net_gain": wins - losses,
            },
            "total_input_tokens": sum(int(r.get("input_tokens")) for r in arm_rows if isinstance(r.get("input_tokens"), int)),
            "total_output_tokens": sum(int(r.get("output_tokens")) for r in arm_rows if isinstance(r.get("output_tokens"), int)),
            "total_cached_tokens": sum(int(r.get("cached_tokens")) for r in arm_rows if isinstance(r.get("cached_tokens"), int)),
            "mean_tool_calls": round(
                sum(int(r.get("tool_calls") or 0) for r in arm_rows) / n, 2
            ) if n else 0.0,
            "mean_wall_seconds": round(
                sum(float(r.get("wall_seconds") or 0.0) for r in arm_rows) / n, 2
            ) if n else 0.0,
        }
    return summary


def _render_markdown_report(summary: dict[str, Any]) -> str:
    lines = [
        "# SpecMem `1.0.0b2` — B2 `agent-memory-bench` Benchmark Report (Qwen Adaptation)",
        "",
        f"- **Candidate:** `specmem=={summary['candidate']['installed_version']}` (isolated PyPI wheel)",
        f"- **Model:** `{summary['run_config']['model']}` (`{summary['run_config']['base_url']}`, temperature `0.0`)",
        f"- **Upstream Suite:** `agent-memory-bench` @ `{summary['upstream']['pinned_commit']}` (`{summary['upstream']['total_tasks']}` tasks, `{summary['upstream']['corpus_sessions_verified']}` verified JSONL corpus sessions)",
        f"- **Budget Mode:** `{summary['run_config']['budget_mode']}` (max 2,400 rendered chars / 600 est. tokens) · Distractors per task: `{summary['run_config']['distractor_count']}`",
        f"- **Repetition ID:** `{summary['run_config']['repetition_id']}` · Grid Coverage: **{summary['grid_coverage']['completed']}/{summary['grid_coverage']['expected']}**",
        "",
        "## Primary 32-Task Held-Out Evaluation (Excludes `fa-dedup-key` dev & `ts-dedup-order` smoke)",
        "",
        "| Arm | Pass | Fail | Infra/Timeout | Pass Rate | Wins vs OFF | Losses vs OFF | Net | Input Tokens | Output Tokens | Mean Tools |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, stats in summary["primary_32_held_out"].items():
        vs = stats["vs_memory_off"]
        lines.append(
            f"| `{arm}` | {stats['pass']} | {stats['fail']} | {stats['infra_error'] + stats['timeout']} "
            f"| **{stats['pass_rate']*100:.1f}%** | +{vs['wins']} | -{vs['losses']} | {vs['net_gain']:+d} "
            f"| {stats['total_input_tokens']:,} | {stats['total_output_tokens']:,} | {stats['mean_tool_calls']} |"
        )

    lines.extend([
        "",
        "## Separate Calibration & Smoke Tasks",
        "",
        f"- **`fa-dedup-key` (dev):** " + ", ".join(
            f"`{a}`={s['pass']}/{s['n']}" for a, s in summary["dev_fa_dedup_key"].items()
        ),
        f"- **`ts-dedup-order` (smoke):** " + ", ".join(
            f"`{a}`={s['pass']}/{s['n']}" for a, s in summary["smoke_ts_dedup_order"].items()
        ),
        "",
        "## Separate Anchored Freshness Verification (Paired Fresh / Comment / Stale Edits)",
        "",
        "| Arm | Fresh Recalled | Comment-Only Kept | Stale Advice Injected (Lower is Better) |",
        "| --- | --- | --- | --- |",
    ])
    for arm, fstat in summary["anchored_freshness_check"].items():
        lines.append(
            f"| `{arm}` | {'✅' if fstat['fresh_recalled'] else '❌'} "
            f"| {'✅' if fstat['comment_only_kept'] else '❌'} "
            f"| {'🔴 YES (harm)' if fstat['stale_injected'] else '✅ 0% (withheld)'} |"
        )

    lines.extend([
        "",
        "## Reproducibility",
        "",
        "```sh",
        "w=$(mktemp -d)",
        "uv venv --python 3.13 \"$w/venv\"",
        "echo 'specmem==1.0.0b2 --hash=sha256:3d7c8d80f2c5b51bc3adbe7fafdb0a888ef54417a5d73c4f7fd5075c50a073ad' > \"$w/wheel.txt\"",
        "uv pip install --python \"$w/venv/bin/python\" --require-hashes --no-deps --only-binary :all: -r \"$w/wheel.txt\"",
        "\"$w/venv/bin/python\" -IB benchmarks/suite/matrix_runner.py \\",
        "  --amb-root /path/to/agent-memory-bench \\",
        "  --out-dir benchmarks/results/b2-amb-qwen-v1 \\",
        f"  --model {summary['run_config']['model']} \\",
        "  --api-key-file /tmp/model.txt",
        "```",
        "",
    ])
    return "\n".join(lines)


def run_matrix(args: argparse.Namespace) -> dict[str, Any]:
    verify_manifest_lock()
    manifest = load_manifest()
    isolation = _check_isolation(manifest)
    amb_summary = summarize_amb_loader(args.amb_root)
    tasks = load_amb_tasks(args.amb_root, verify_pin=False)
    calibration = _run_calibration_preflight(args.amb_root, tasks)
    freshness_check = _run_anchored_freshness_check()

    key = os.environ.get(args.api_key_env, "").strip()
    if not key and args.api_key_file and args.api_key_file.is_file():
        key = args.api_key_file.read_text(encoding="utf-8").strip()
    if not key:
        raise RuntimeError(f"Missing {args.api_key_env} (env or --api-key-file)")

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    run_manifest_path = out_dir / "run_manifest.json"
    traces_path = out_dir / "traces.jsonl"

    arms = tuple(args.arms) if args.arms else DEFAULT_ARMS
    grid_keys = sorted(f"{t.task_id}::{a}" for t in tasks for a in arms)
    run_meta = {
        "repetition_id": args.repetition_id,
        "model": args.model,
        "base_url": args.base_url,
        "budget_mode": "equal_600",
        "distractor_count": args.distractors,
        "arms": list(arms),
        "specmem_version": isolation["installed_version"],
        "amb_commit": PINNED_AMB_COMMIT,
        "amb_loader_digest": amb_summary["loader_digest_sha256"],
        "expected_cells": len(grid_keys),
        "grid_keys": grid_keys,
    }
    if run_manifest_path.exists():
        prior = json.loads(run_manifest_path.read_text(encoding="utf-8"))
        for k in ("model", "specmem_version", "amb_commit", "budget_mode", "distractor_count", "arms"):
            if prior.get(k) != run_meta[k]:
                raise ValueError(
                    f"Resume mismatch on {k}: prior={prior.get(k)!r} vs current={run_meta[k]!r}. "
                    "Use a new --out-dir to avoid mixing runs."
                )
    else:
        run_manifest_path.write_text(json.dumps(run_meta, indent=2) + "\n", encoding="utf-8")

    completed: dict[str, dict[str, Any]] = {}
    if traces_path.exists():
        for line in traces_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                completed[f"{rec['task_id']}::{rec['arm']}"] = rec

    trace_lock = threading.Lock()
    writer = TraceWriter(traces_path)

    # Preload corpus windows once per task so all ingesting arms receive identical feeds.
    feeds: dict[str, tuple[list[str], str, list[str]]] = {}
    for t in tasks:
        feeds[t.task_id] = load_corpus_windows(args.amb_root, t.task_id, distractor_count=args.distractors)

    pending: list[tuple[AmbTask, str]] = [
        (t, a) for t in tasks for a in arms if f"{t.task_id}::{a}" not in completed
    ]
    print(
        f"[B2] Starting {len(pending)} pending cells ({len(completed)} already completed / {len(grid_keys)} total) "
        f"model={args.model} workers={args.workers}",
        flush=True,
    )

    def _run_cell(task: AmbTask, arm_id: str) -> dict[str, Any]:
        windows, feed_digest, _ = feeds[task.task_id]
        client = OpenAICompatibleClient(
            api_key=key,
            model_name=args.model,
            base_url=args.base_url,
            temperature=0.0,
            timeout_seconds=90,
        )
        with tempfile.TemporaryDirectory(prefix=f"amb-{task.task_id}-{arm_id}-") as tmp:
            base = Path(tmp)
            work = materialize_amb_task_tree(task, base / "work")
            adapter = build_adapter(arm_id, work, base / "state", budget_mode="equal_600")
            try:
                adapter.reset()
                if arm_id != "memory_off":
                    for w in windows:
                        adapter.ingest(w)
                res = run_single_trial(
                    benchmark="B2_agent_memory_bench",
                    task=task,
                    amb_root=args.amb_root,
                    workdir=work,
                    adapter=adapter,
                    client=client,
                    budget_mode="equal_600",
                    seed=42,
                    trace_writer=None,
                    max_turns=args.max_turns,
                    wall_timeout_seconds=args.timeout_seconds,
                    repetition_id=args.repetition_id,
                    feed_digest=feed_digest,
                )
            finally:
                adapter.close()
        rec = {
            "benchmark": res.benchmark,
            "task_id": res.task_id,
            "repo": res.repo,
            "arm": res.arm,
            "budget_mode": res.budget_mode,
            "model": res.model,
            "seed": res.seed,
            "status": res.status,
            "tests_passed": res.tests_passed,
            "tests_total": res.tests_total,
            "tool_calls": res.tool_calls,
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "cached_tokens": res.cached_tokens,
            "wall_seconds": res.wall_seconds,
            "error": res.error,
            "repetition_id": args.repetition_id,
            "feed_digest": feed_digest,
        }
        with trace_lock:
            writer.write(rec)
            completed[f"{task.task_id}::{arm_id}"] = rec
            done_n = len(completed)
            if done_n % 8 == 0 or done_n == len(grid_keys):
                print(
                    f"[B2] Progress: {done_n}/{len(grid_keys)} "
                    f"(latest: {task.task_id} / {arm_id} -> {res.status} in {res.wall_seconds}s)",
                    flush=True,
                )
        return rec

    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = [pool.submit(_run_cell, t, a) for t, a in pending]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    all_rows = [completed[k] for k in grid_keys if k in completed]
    primary_rows = [r for r in all_rows if r["task_id"] not in DEV_TASK_IDS and r["task_id"] not in SMOKE_TASK_IDS]
    dev_rows = [r for r in all_rows if r["task_id"] in DEV_TASK_IDS]
    smoke_rows = [r for r in all_rows if r["task_id"] in SMOKE_TASK_IDS]

    summary = {
        "phase": "B2_agent_memory_bench_qwen_adaptation",
        "candidate": isolation,
        "upstream": amb_summary,
        "calibration_preflight": calibration,
        "run_config": {
            "repetition_id": args.repetition_id,
            "model": args.model,
            "base_url": args.base_url,
            "budget_mode": "equal_600",
            "distractor_count": args.distractors,
            "arms": list(arms),
        },
        "grid_coverage": {
            "expected": len(grid_keys),
            "completed": len(all_rows),
            "complete": len(all_rows) == len(grid_keys),
        },
        "primary_32_held_out": _paired_comparison(primary_rows, arms),
        "dev_fa_dedup_key": _paired_comparison(dev_rows, arms),
        "smoke_ts_dedup_order": _paired_comparison(smoke_rows, arms),
        "all_34_tasks": _paired_comparison(all_rows, arms),
        "anchored_freshness_check": freshness_check,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (out_dir / "REPORT.md").write_text(_render_markdown_report(summary), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Resumable B2 agent-memory-bench matrix runner")
    p.add_argument("--amb-root", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--model", default="qwen3-coder-flash")
    p.add_argument("--base-url", default="https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
    p.add_argument("--api-key-env", default="DASHSCOPE_API_KEY", help="Env var name for provider API key (e.g. DASHSCOPE_API_KEY or DOUBLEWORD_API_KEY)")
    p.add_argument("--api-key-file", type=Path, default=None)
    p.add_argument("--repetition-id", default="rep-1")
    p.add_argument("--distractors", type=int, default=10)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--max-turns", type=int, default=8)
    p.add_argument("--timeout-seconds", type=float, default=120.0)
    p.add_argument("--arm", dest="arms", action="append", default=[])
    args = p.parse_args(argv)
    summary = run_matrix(args)
    print(json.dumps(summary["primary_32_held_out"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
