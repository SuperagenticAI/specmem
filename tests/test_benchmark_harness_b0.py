"""Contract & fairness tests for the frozen B0 benchmark harness."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parents[1] / "benchmarks"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from suite.adapters import build_adapter
from suite.manifest import (
    MANIFEST_PATH,
    compute_manifest_sha256,
    is_excluded_path,
    load_manifest,
    verify_manifest_lock,
)
from suite.runner import main as runner_main
from suite.scoring import LiveTaskResult, TraceWriter, aggregate_live


class BenchmarkHarnessB0Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@e.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "billing.py").write_text("def fee():\n    return 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

    def test_manifest_lock_and_tamper_detection(self):
        res = verify_manifest_lock()
        self.assertTrue(res["verified"])
        self.assertEqual(res["sha256"], compute_manifest_sha256(MANIFEST_PATH))

        tampered = self.base / "manifest.json"
        tampered.write_text(MANIFEST_PATH.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            verify_manifest_lock(manifest_path=tampered)

    def test_manifest_excludes_memoon_and_separates_tracks(self):
        data = load_manifest()
        self.assertEqual(data["candidate"]["version"], "1.0.0b2")
        self.assertTrue(data["tracks"]["offline_retrieval"]["reported_separately"])
        self.assertTrue(data["tracks"]["live_agent"]["reported_separately"])
        excluded_ids = {c["id"] for c in data["excluded_competitors"]}
        self.assertIn("memoon", excluded_ids)
        comp_ids = {c["id"] for c in data["competitors"]}
        self.assertNotIn("memoon", comp_ids)
        self.assertIn("supermemory", comp_ids)
        self.assertIn("static_guidance", comp_ids)
        self.assertIn("native_cli_memory", comp_ids)

    def test_anti_leakage_blocks_hidden_tests_and_secrets(self):
        self.assertTrue(is_excluded_path("tests/test_billing.py"))
        self.assertTrue(is_excluded_path("gold_patch.diff"))
        self.assertTrue(is_excluded_path(".env"))
        self.assertFalse(is_excluded_path("billing.py"))

        adapter = build_adapter("specmem_fresh", self.repo, self.base / "st")
        self.addCleanup(adapter.close)
        with self.assertRaises(ValueError):
            adapter.ingest("leaked test", files=["tests/test_billing.py"])

    def test_ablation_freshness_delta(self):
        lex = build_adapter("specmem_lexical", self.repo, self.base / "st_lex")
        fresh = build_adapter("specmem_fresh", self.repo, self.base / "st_fresh")
        self.addCleanup(lex.close)
        self.addCleanup(fresh.close)

        lex.ingest("fee returns integer 1", files=["billing.py"], symbols=["fee"])
        fresh.ingest("fee returns integer 1", files=["billing.py"], symbols=["fee"])

        # Mutate billing.py -> fresh withholds stale advice, lexical still injects it.
        (self.repo / "billing.py").write_text("def fee():\n    return 999\n", encoding="utf-8")
        self.assertTrue(lex.recall("fee", paths=["billing.py"]).items)
        self.assertFalse(fresh.recall("fee", paths=["billing.py"]).items)

    def test_live_mode_blocked_until_codex_b0_approved(self):
        rc = runner_main(["--mode", "live-agent"])
        self.assertEqual(rc, 2)

    def test_trace_redaction_and_live_aggregation(self):
        out = self.base / "trace.jsonl"
        writer = TraceWriter(out)
        r1 = LiveTaskResult(
            benchmark="B2",
            task_id="t1",
            repo="r",
            arm="specmem_full",
            budget_mode="equal_600",
            model="qwen3-coder-plus",
            seed=42,
            status="pass",
            tests_passed=5,
            tests_total=5,
            tool_calls=4,
            input_tokens=1200,
        )
        r2 = LiveTaskResult(
            benchmark="B2",
            task_id="t2",
            repo="r",
            arm="specmem_full",
            budget_mode="equal_600",
            model="qwen3-coder-plus",
            seed=42,
            status="regression",
            tests_passed=3,
            tests_total=5,
            regressed_prior_task=True,
            error="failed with sk-supersecret1234567890",
        )
        writer.write(r1)
        writer.write(r2)
        raw = out.read_text(encoding="utf-8")
        self.assertNotIn("sk-supersecret1234567890", raw)
        self.assertIn("[REDACTED]", raw)

        agg = aggregate_live([r1, r2])
        self.assertEqual(agg["pass_rate"], 0.5)
        self.assertEqual(agg["regression_count"], 1)
        self.assertEqual(agg["status_counts"]["regression"], 1)

    def test_raw_fts_transcripts_restart_persistence_and_forget(self):
        state = self.base / "fts_state"
        a1 = build_adapter("raw_fts_transcripts", self.repo, state, budget_mode="equal_600")
        a1.reset()
        rid = a1.ingest("Always keep the first occurrence of each event_id")
        self.assertIsNotNone(rid)
        a1.close()

        a2 = build_adapter("raw_fts_transcripts", self.repo, state, budget_mode="equal_600")
        self.addCleanup(a2.close)
        hit = a2.recall("first occurrence event_id")
        self.assertEqual(len(hit.items), 1)
        self.assertLessEqual(hit.estimated_tokens, 600)
        self.assertTrue(a2.forget(rid))
        self.assertEqual(a2.recall("first occurrence event_id").items, [])

    def test_b02_pilot_dry_run_lifecycle(self):
        from suite.runner import run_b02_pilot_dry_run

        report = run_b02_pilot_dry_run()
        self.assertTrue(report["visible_tree_digests_matched"])
        self.assertEqual(report["paired_by_arm"]["memory_off"]["summary"]["pass_rate"], 0.0)
        self.assertEqual(report["paired_by_arm"]["raw_fts_transcripts"]["summary"]["pass_rate"], 1.0)
        self.assertEqual(report["paired_by_arm"]["specmem_fresh"]["summary"]["pass_rate"], 1.0)
        self.assertTrue(report["paired_by_arm"]["specmem_fresh"]["summary"]["is_pilot"])

    def test_raw_fts_long_transcript_windowing(self):
        state = self.base / "fts_long"
        a = build_adapter("raw_fts_transcripts", self.repo, state, budget_mode="equal_600")
        self.addCleanup(a.close)
        a.reset()
        long_text = ("padding " * 400) + "UNIQUE_NEEDLE_FACT keep first occurrence " + ("more " * 400)
        self.assertGreater(len(long_text), 4000)
        a.ingest(long_text)
        hit = a.recall("UNIQUE_NEEDLE_FACT")
        self.assertEqual(len(hit.items), 1)
        self.assertIn("UNIQUE_NEEDLE_FACT", hit.items[0]["text"])
        self.assertLessEqual(hit.estimated_tokens, 600)

    def test_live_driver_sandbox_and_scripted_trial(self):
        from suite.live_driver import (
            ModelTurn,
            ScriptedModelClient,
            execute_workspace_tool,
        )

        # Workspace tool must reject traversal outside workdir.
        with self.assertRaises(ValueError):
            execute_workspace_tool(self.repo, "read_file", {"path": "../outside.txt"})

        out = execute_workspace_tool(
            self.repo, "write_file", {"path": "hello.py", "content": "print('hi')\n"}
        )
        self.assertIn("OK", out)
        run_out = execute_workspace_tool(self.repo, "run_python", {"script": "hello.py"})
        self.assertIn("EXIT 0", run_out)
        self.assertIn("hi", run_out)
        # Scripted client smoke check
        c = ScriptedModelClient([ModelTurn(content="ok", tool_calls=[], input_tokens=10, output_tokens=2)])
        t = c.chat([], [])
        self.assertEqual(t.input_tokens, 10)


if __name__ == "__main__":
    unittest.main()
