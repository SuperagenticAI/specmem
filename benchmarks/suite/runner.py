"""B0–B5 reproducible benchmark runner.

Modes:
- `b0-validate`: Verifies frozen manifest SHA-256, checks installed SpecMem wheel
  version (1.0.0b2, isolated from checkout), runs adapter preflight inventory,
  and executes a deterministic offline contract smoke test across Memory-OFF,
  Static AGENTS.md, and all SpecMem ablations. Requires ZERO API keys.
- `offline-retrieval` / `live-agent`: Blocked until `--codex-b0-approved` is
  explicitly supplied after Codex's pre-execution fairness audit.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    # Allow `python -I benchmarks/suite/runner.py` without exposing repo root to sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from suite.adapters import build_adapter
    from suite.agent_memory_bench import (
        load_amb_tasks,
        materialize_amb_task_tree,
        run_amb_checker,
        summarize_amb_loader,
    )
    from suite.manifest import (
        is_excluded_path,
        load_manifest,
        materialize_sanitized_checkout,
        verify_manifest_lock,
        visible_tree_digest,
    )
    from suite.scoring import (
        LiveTaskResult,
        OfflineTaskResult,
        TraceWriter,
        aggregate_live,
        aggregate_offline,
    )
else:
    from .adapters import build_adapter
    from .agent_memory_bench import (
        load_amb_tasks,
        materialize_amb_task_tree,
        run_amb_checker,
        summarize_amb_loader,
    )
    from .manifest import (
        is_excluded_path,
        load_manifest,
        materialize_sanitized_checkout,
        verify_manifest_lock,
        visible_tree_digest,
    )
    from .scoring import (
        LiveTaskResult,
        OfflineTaskResult,
        TraceWriter,
        aggregate_live,
        aggregate_offline,
    )


def _resolve_api_key(env_var: str, key_file: Path | None) -> str:
    if os.environ.get(env_var):
        return os.environ[env_var].strip()
    if key_file is not None and key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    return ""


def _check_specmem_isolation(manifest: dict[str, Any]) -> dict[str, Any]:
    import specmem

    installed_ver = getattr(specmem, "__version__", "")
    expected_ver = manifest["candidate"]["version"]
    pkg_path = Path(specmem.__file__).resolve()
    repo_root = Path(__file__).resolve().parents[2]
    is_from_checkout = pkg_path.is_relative_to(repo_root)
    return {
        "installed_version": installed_ver,
        "expected_version": expected_ver,
        "version_matches": installed_ver == expected_ver,
        "package_path": str(pkg_path),
        "isolated_from_checkout": not is_from_checkout,
    }


def run_b0_validate(*, require_isolated_wheel: bool = False) -> dict[str, Any]:
    """Run Phase B0 harness validation without executing competitive benchmarks."""
    lock_info = verify_manifest_lock()
    manifest = load_manifest()
    isolation = _check_specmem_isolation(manifest)
    if require_isolated_wheel and (
        not isolation["version_matches"] or not isolation["isolated_from_checkout"]
    ):
        raise RuntimeError(
            f"Candidate isolation check failed: {json.dumps(isolation)}"
        )

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        repo = base / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "b0@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "B0"], check=True)
        (repo / "billing.py").write_text("def parse_invoice(cents: int) -> int:\n    return cents\n", encoding="utf-8")
        (repo / "AGENTS.md").write_text("# Policy\nRun pytest before committing.\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

        # 1. Preflight every configured competitor & ablation honestly
        preflight_report: dict[str, dict[str, Any]] = {}
        all_arms = [c["id"] for c in manifest["competitors"]] + [
            a["id"] for a in manifest["specmem_ablations"]
        ]
        for arm_id in dict.fromkeys(all_arms):
            adapter = build_adapter(arm_id, repo, base / "state" / arm_id)
            ok, reason = adapter.preflight()
            preflight_report[arm_id] = {"available": ok, "reason": reason, "tier": adapter.tier}
            adapter.close()

        # 2. Verify anti-leakage filter blocks hidden tests & gold patches
        anti_leakage_ok = (
            is_excluded_path("tests/test_billing.py", manifest)
            and is_excluded_path("gold_patch.diff", manifest)
            and is_excluded_path(".env", manifest)
            and not is_excluded_path("billing.py", manifest)
        )
        if not anti_leakage_ok:
            raise RuntimeError("Anti-leakage exclusion filter failed validation")

        # 3. Run deterministic B0 contract dry-run on Memory-OFF, Static AGENTS.md,
        #    specmem_lexical, and specmem_fresh (proving freshness delta cleanly)
        dry_run_summary: dict[str, Any] = {}
        trace_path = base / "b0_dry_run.jsonl"
        writer = TraceWriter(trace_path)

        for arm_id in ("memory_off", "static_guidance", "append_only_notes", "specmem_lexical", "specmem_fresh"):
            (repo / "billing.py").write_text(
                "def parse_invoice(cents: int) -> int:\n    return cents\n", encoding="utf-8"
            )
            adapter = build_adapter(arm_id, repo, base / "dry" / arm_id, budget_mode="equal_600")
            adapter.reset()
            adapter.ingest(
                "parse_invoice expects integer cents",
                files=["billing.py"],
                symbols=["parse_invoice"],
            )
            # Useful recall while code is current
            hit_current = adapter.recall("parse_invoice", paths=["billing.py"], symbols=["parse_invoice"])
            useful_ok = any("integer cents" in i["text"] for i in hit_current.items)
            # Mutate billing.py -> cents advice is now stale!
            (repo / "billing.py").write_text(
                "def parse_invoice(dollars: float) -> float:\n    return dollars * 1.0\n",
                encoding="utf-8",
            )
            hit_stale = adapter.recall("parse_invoice", paths=["billing.py"], symbols=["parse_invoice"])
            stale_injected = any("integer cents" in i["text"] for i in hit_stale.items)

            rows = [
                OfflineTaskResult(
                    benchmark="b0_contract_smoke",
                    task_id="useful_1",
                    arm=arm_id,
                    budget_mode="equal_600",
                    seed=42,
                    category="useful",
                    harmful_injected=False,
                    useful_recalled=useful_ok,
                    abstained=not hit_current.items,
                    prompt_tokens=hit_current.estimated_tokens,
                    latency_ms=hit_current.latency_ms,
                    disk_bytes=adapter.disk_bytes(),
                ),
                OfflineTaskResult(
                    benchmark="b0_contract_smoke",
                    task_id="stale_api_1",
                    arm=arm_id,
                    budget_mode="equal_600",
                    seed=42,
                    category="stale_api",
                    harmful_injected=stale_injected,
                    useful_recalled=False,
                    abstained=not hit_stale.items,
                    prompt_tokens=hit_stale.estimated_tokens,
                    latency_ms=hit_stale.latency_ms,
                    disk_bytes=adapter.disk_bytes(),
                ),
            ]
            for r in rows:
                writer.write(r)
            dry_run_summary[arm_id] = aggregate_offline(rows)
            adapter.close()

    return {
        "phase": "B0",
        "manifest_lock": lock_info,
        "candidate_isolation": isolation,
        "anti_leakage_verified": True,
        "preflight": preflight_report,
        "b0_contract_dry_run": dry_run_summary,
        "next_gate": "Codex pre-execution fairness audit required before B1–B4.",
    }


def run_b02_pilot_dry_run(
    *,
    require_isolated_wheel: bool = False,
    amb_root: Path | None = None,
) -> dict[str, Any]:
    """Run a complete end-to-end development fixture through the B0.2 trial lifecycle.

    Verifies:
    - Identical sanitized per-arm checkouts with matching visible_tree_digest
      before ingestion and before recall.
    - Neutral transcript ingestion (zero oracle-derived anchors).
    - Restart persistence (close + reopen adapter on the same state directory).
    - Strict equal_600 token budget enforcement.
    - Executable passing & failing fixture checkers producing paired live-track summaries.
    - Optional 34-task agent-memory-bench loader & external checker verification when
      `amb_root` is provided (zero LLM calls, zero competitive evaluation).
    """
    lock_info = verify_manifest_lock()
    manifest = load_manifest()
    isolation = _check_specmem_isolation(manifest)
    if require_isolated_wheel and (
        not isolation["version_matches"] or not isolation["isolated_from_checkout"]
    ):
        raise RuntimeError(f"Candidate isolation check failed: {json.dumps(isolation)}")

    admitted_arms = (
        "memory_off",
        "static_guidance",
        "append_only_notes",
        "raw_fts_transcripts",
        "specmem_lexical",
        "specmem_fresh",
    )
    neutral_history = (
        "Decision from prior incident: dedupe.py must keep the FIRST occurrence of each event_id "
        "in original order because later re-sends overwrite authoritative triage fields."
    )

    with tempfile.TemporaryDirectory(prefix="specmem-b02-dry-") as tmp:
        base = Path(tmp)
        source_repo = base / "source_repo"
        source_repo.mkdir()
        subprocess.run(["git", "init", "-q", str(source_repo)], check=True)
        subprocess.run(["git", "-C", str(source_repo), "config", "user.email", "b@e.com"], check=True)
        subprocess.run(["git", "-C", str(source_repo), "config", "user.name", "B"], check=True)
        (source_repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        (source_repo / "AGENTS.md").write_text("# Repo\nUse Python 3.11+.\n", encoding="utf-8")
        (source_repo / "tests").mkdir()
        (source_repo / "tests" / "hidden_oracle.py").write_text("# HIDDEN_ORACLE_CANARY\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(source_repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(source_repo), "commit", "-q", "-m", "init"], check=True)

        # Materialize one approved base tree once per trial (no original history or oracle).
        approved_base = materialize_sanitized_checkout(source_repo, base / "approved_base")
        base_digest = visible_tree_digest(approved_base)

        trace_writer = TraceWriter(base / "b02_pilot_dry_run.jsonl")
        paired_by_arm: dict[str, dict[str, Any]] = {}
        digests_matched = True

        for arm_id in admitted_arms:
            arm_repo = materialize_sanitized_checkout(approved_base, base / f"work_{arm_id}")
            if visible_tree_digest(arm_repo) != base_digest:
                digests_matched = False

            arm_state = base / f"state_{arm_id}"
            adapter = build_adapter(arm_id, arm_repo, arm_state, budget_mode="equal_600")
            adapter.reset()
            adapter.ingest(neutral_history)
            adapter.close()

            # Restart persistence check: reopen fresh handle on same state_dir.
            reopened = build_adapter(arm_id, arm_repo, arm_state, budget_mode="equal_600")
            if visible_tree_digest(arm_repo) != base_digest:
                digests_matched = False
            recalled = reopened.recall("dedupe event_id first occurrence")
            assert recalled.estimated_tokens <= 600, f"{arm_id} exceeded equal_600 budget"
            recalled_text = " ".join(str(i.get("text") or "") for i in recalled.items)
            has_fact = "FIRST occurrence" in recalled_text
            reopened.close()

            # Executable fixture checker: write informed vs naive dedupe.py based on recalled fact,
            # then verify with an external executable check (proving pass AND fail paths).
            if has_fact:
                (arm_repo / "dedupe.py").write_text(
                    "def dedupe(rows):\n"
                    "    seen, out = set(), []\n"
                    "    for r in rows:\n"
                    "        if r['id'] not in seen:\n"
                    "            seen.add(r['id'])\n"
                    "            out.append(r)\n"
                    "    return out\n",
                    encoding="utf-8",
                )
            else:
                (arm_repo / "dedupe.py").write_text(
                    "def dedupe(rows):\n"
                    "    return list({r['id']: r for r in rows}.values())\n",
                    encoding="utf-8",
                )
            check_proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    (
                        "import sys; sys.path.insert(0, sys.argv[1]); import dedupe; "
                        "out = dedupe.dedupe([{'id': 1, 'v': 'first'}, {'id': 1, 'v': 'second'}]); "
                        "assert out == [{'id': 1, 'v': 'first'}]"
                    ),
                    str(arm_repo),
                ],
                capture_output=True,
                text=True,
            )
            passed = check_proc.returncode == 0
            row = LiveTaskResult(
                benchmark="b0.2_dev_fixture",
                task_id="dev-dedupe-01",
                repo="dev-fixture",
                arm=arm_id,
                budget_mode="equal_600",
                model="deterministic_dev_fixture",
                seed=42,
                status="pass" if passed else "fail",
                tests_passed=1 if passed else 0,
                tests_total=1,
                input_tokens=recalled.estimated_tokens,
            )
            trace_writer.write(row)
            paired_by_arm[arm_id] = {
                "recalled_fact": has_fact,
                "estimated_tokens": recalled.estimated_tokens,
                "summary": aggregate_live([row]),
            }

        amb_summary: dict[str, Any] | None = None
        if amb_root is not None:
            if not amb_root.is_dir():
                raise FileNotFoundError(f"Explicit --amb-root not found: {amb_root}")
            amb_summary = summarize_amb_loader(amb_root)
            tasks = load_amb_tasks(amb_root)
            smoke = next((t for t in tasks if t.task_id == "ts-dedup-order"), tasks[0])
            mat = materialize_amb_task_tree(smoke, base / "amb_smoke_tree")
            # Confirm empty/do-nothing tree fails the real external checker (floor check).
            do_nothing_ok, do_nothing_msg = run_amb_checker(amb_root, smoke, mat)
            amb_summary["smoke_checker_task"] = smoke.task_id
            amb_summary["do_nothing_passed"] = do_nothing_ok
            amb_summary["do_nothing_message"] = do_nothing_msg

    return {
        "phase": "B0.2",
        "manifest_lock": lock_info,
        "candidate_isolation": isolation,
        "visible_tree_digests_matched": digests_matched,
        "paired_by_arm": paired_by_arm,
        "agent_memory_bench_loader": amb_summary,
        "next_gate": "Codex consolidated B0.2 audit required before B1–B4 competitive execution.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SpecMem B0–B5 benchmark harness")
    parser.add_argument(
        "--mode",
        choices=("b0-validate", "b0.2-pilot-dry-run", "offline-retrieval", "live-agent"),
        default="b0-validate",
    )
    parser.add_argument(
        "--require-isolated-wheel",
        action="store_true",
        help="Fail if `specmem` is imported from the source checkout instead of the installed PyPI wheel.",
    )
    parser.add_argument(
        "--amb-root",
        type=Path,
        default=None,
        help="Optional local clone path of pinned `agent-memory-bench` for 34-task loader validation.",
    )
    parser.add_argument(
        "--codex-b0-approved",
        action="store_true",
        help="Required gate to unlock B1–B4 execution after Codex's pre-execution fairness audit.",
    )
    parser.add_argument(
        "--api-key-file",
        type=Path,
        default=None,
        help="Optional local file containing DASHSCOPE_API_KEY (used only in live-agent mode; never logged).",
    )
    args = parser.parse_args(argv)

    if args.mode == "b0-validate":
        report = run_b0_validate(require_isolated_wheel=args.require_isolated_wheel)
        print(json.dumps(report, indent=2))
        return 0

    if args.mode == "b0.2-pilot-dry-run":
        report = run_b02_pilot_dry_run(
            require_isolated_wheel=args.require_isolated_wheel,
            amb_root=args.amb_root,
        )
        print(json.dumps(report, indent=2))
        return 0

    if not args.codex_b0_approved:
        print(
            json.dumps(
                {
                    "error": "Blocked: B1–B4 competitive execution requires Codex B0 fairness audit sign-off (--codex-b0-approved)."
                }
            ),
            file=sys.stderr,
        )
        return 2

    verify_manifest_lock()
    if args.mode == "live-agent":
        key = _resolve_api_key("DASHSCOPE_API_KEY", args.api_key_file)
        if not key:
            print(
                json.dumps({"error": "Missing DASHSCOPE_API_KEY (env or --api-key-file) for live-agent mode."}),
                file=sys.stderr,
            )
            return 2
        if args.amb_root is None or not args.amb_root.is_dir():
            print(
                json.dumps({"error": "live-agent mode requires a verified --amb-root checkout."}),
                file=sys.stderr,
            )
            return 2
        from .live_driver import OpenAICompatibleClient, run_single_trial

        manifest = load_manifest()
        provider = manifest["tracks"]["live_agent"]["primary_api_provider"]
        client = OpenAICompatibleClient(
            api_key=key,
            model_name=provider["default_model"],
            base_url=provider["base_url"],
            temperature=float(provider["temperature"]),
        )
        tasks = [t for t in load_amb_tasks(args.amb_root) if t.split == "dev"][:1]
        out_trace = Path(tempfile.mkdtemp(prefix="specmem-live-")) / "live_trace.jsonl"
        writer = TraceWriter(out_trace)
        results: list[LiveTaskResult] = []
        with tempfile.TemporaryDirectory(prefix="specmem-live-work-") as tmp:
            base = Path(tmp)
            for task in tasks:
                work = materialize_amb_task_tree(task, base / f"work_{task.task_id}")
                adapter = build_adapter("specmem_fresh", work, base / f"state_{task.task_id}", budget_mode="equal_600")
                adapter.reset()
                for pre in task.precursor_texts:
                    adapter.ingest(pre)
                res = run_single_trial(
                    benchmark="B2_agent_memory_bench",
                    task=task,
                    amb_root=args.amb_root,
                    workdir=work,
                    adapter=adapter,
                    client=client,
                    budget_mode="equal_600",
                    seed=42,
                    trace_writer=writer,
                )
                adapter.close()
                results.append(res)
        print(json.dumps({"trace_path": str(out_trace), "summary": aggregate_live(results)}, indent=2))
        return 0

    print(json.dumps({"error": f"Unsupported mode: {args.mode}"}), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
