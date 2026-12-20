"""Comprehensive unit & integration tests for SpecMem 1.0b1 (Milestones S1–S3)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from specmem import (
    RepositoryMemory,
    build_symbol_graph,
    extract_candidate_anchors,
    git_blob_sha1,
    install_hooks,
    run_dream,
    symbol_body_hashes,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _init_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    return root


class SpecMemV1UpgradesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.repo = _init_repo(self.base / "repo")
        self.state = self.base / "state"
        self.env = {**os.environ, "SPECMEM_HOME": str(self.state)}

    def tearDown(self):
        self._tmp.cleanup()

    def test_pure_python_git_blob_sha1_matches_git_and_rejects_symlinks(self):
        f = self.repo / "billing.py"
        f.write_text("def parse_invoice(x: int) -> int:\n    return x * 100\n", encoding="utf-8")
        _git(self.repo, "add", "billing.py")
        _git(self.repo, "commit", "-q", "-m", "init")

        expected = _git(self.repo, "hash-object", "--no-filters", "billing.py")
        actual = git_blob_sha1(self.repo, "billing.py")
        self.assertEqual(actual, expected)

        secret = self.base / "outside.txt"
        secret.write_text("SECRET_TOKEN=123", encoding="utf-8")
        link = self.repo / "alias.py"
        link.symlink_to(secret)
        with self.assertRaises(ValueError):
            git_blob_sha1(self.repo, "alias.py")

    def test_symbol_body_freshness_comment_edit_stays_current_logic_edit_goes_stale(self):
        src = self.repo / "invoice.py"
        src.write_text(
            "def parse_invoice(cents: int) -> int:\n"
            "    return cents\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "invoice.py")
        _git(self.repo, "commit", "-q", "-m", "init")

        hashes = symbol_body_hashes(self.repo, "invoice.py", ("parse_invoice",))
        self.assertIn("parse_invoice", hashes)

        with RepositoryMemory(self.repo, "billing", home=self.state) as mem:
            rec = mem.remember(
                "parse_invoice takes integer cents",
                files=["invoice.py"],
                symbols=["parse_invoice"],
            )
            self.assertIsNotNone(rec)
            self.assertEqual(len(mem.recall("parse_invoice").items), 1)

            # Comment-only edit: file SHA changes, but AST body of parse_invoice is identical.
            src.write_text(
                "# Added a helpful comment\n"
                "def parse_invoice(cents: int) -> int:\n"
                "    # inline comment\n"
                "    return cents\n",
                encoding="utf-8",
            )
            comment_res = mem.recall("parse_invoice")
            self.assertEqual(len(comment_res.items), 1)
            self.assertEqual(comment_res.items[0].applicability_reason, "symbol_body_unchanged")
            self.assertEqual(len(comment_res.stale), 0)

            # Real logic change: must become stale and be withheld!
            src.write_text(
                "def parse_invoice(dollars: float) -> float:\n"
                "    return dollars * 1.0\n",
                encoding="utf-8",
            )
            logic_res = mem.recall("parse_invoice")
            self.assertEqual(len(logic_res.items), 0)
            self.assertEqual(len(logic_res.stale), 1)

    def test_task_scope_ttl_never_leaks_after_expiry(self):
        with RepositoryMemory(self.repo, "billing", home=self.state) as mem:
            rec = mem.remember(
                "Just for this task disable cache validation",
                scope="task",
                ttl_seconds=1,
            )
            self.assertIsNotNone(rec)
            self.assertEqual(rec.scope, "task")
            self.assertEqual(len(mem.recall("disable cache validation").items), 1)

            time.sleep(1.15)
            after = mem.recall("disable cache validation")
            self.assertEqual(len(after.items), 0)
            self.assertEqual(len(after.stale), 0)

    def test_contradiction_detection_and_supersede_conflicts(self):
        src = self.repo / "auth.py"
        src.write_text("def verify_token(tok):\n    return bool(tok)\n", encoding="utf-8")
        _git(self.repo, "add", "auth.py")
        _git(self.repo, "commit", "-q", "-m", "init")

        with RepositoryMemory(self.repo, "sec", home=self.state) as mem:
            r1 = mem.remember(
                "Always use HS256 for verify_token",
                files=["auth.py"],
                symbols=["verify_token"],
            )
            conflicts = mem.find_conflicts(
                "Never use HS256 for verify_token; prefer RS256",
                files=["auth.py"],
                symbols=["verify_token"],
            )
            self.assertTrue(any(c["id"] == r1.id for c in conflicts))

            r2 = mem.remember(
                "Never use HS256 for verify_token; prefer RS256",
                files=["auth.py"],
                symbols=["verify_token"],
                supersede_conflicts=True,
            )
            self.assertIsNotNone(r2)
            hits = mem.recall("verify_token HS256")
            hit_ids = [h.record.id for h in hits.items]
            self.assertIn(r2.id, hit_ids)
            self.assertNotIn(r1.id, hit_ids)

    def test_mcp_propose_anchors_automatically_and_supports_task_scope(self):
        src = self.repo / "pkg" / "runner.py"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("def run_pipeline():\n    return True\n", encoding="utf-8")
        _git(self.repo, "add", "pkg/runner.py")
        _git(self.repo, "commit", "-q", "-m", "init")

        cand_files, cand_syms = extract_candidate_anchors(
            self.repo, "In pkg/runner.py, `run_pipeline` must return a bool."
        )
        self.assertIn("pkg/runner.py", cand_files)
        self.assertIn("run_pipeline", cand_syms)

        rows = [
            {"method": "initialize", "id": 1},
            {"method": "notifications/initialized"},
            {
                "method": "tools/call",
                "id": 2,
                "params": {
                    "name": "propose",
                    "arguments": {
                        "text": "In pkg/runner.py, `run_pipeline` must return a bool.",
                        "scope": "task",
                        "ttl_seconds": 600,
                    },
                },
            },
        ]
        wire = "".join(json.dumps(dict(r, jsonrpc="2.0")) + "\n" for r in rows)
        proc = subprocess.run(
            [sys.executable, "-m", "specmem.mcp", "--repo", str(self.repo), "--agent", "mcp-test"],
            input=wire,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        responses = [json.loads(line) for line in proc.stdout.strip().splitlines()]
        payload = json.loads(responses[-1]["result"]["content"][0]["text"])
        self.assertEqual(payload["status"], "proposed")

        with RepositoryMemory(self.repo, "mcp-test", home=self.state) as mem:
            records = mem.store.list_records(allowed_scopes=mem.scopes)
            self.assertEqual(len(records), 1)
            rec = records[0]["record"]
            self.assertEqual(rec["scope"], "task")
            ev_paths = [p for e in rec["evidence"] for p in e["file_paths"]]
            ev_syms = [s for e in rec["evidence"] for s in e["symbols"]]
            self.assertIn("pkg/runner.py", ev_paths)
            self.assertIn("run_pipeline", ev_syms)

    def test_git_grep_fast_path_and_incremental_sqlite_graph_cache(self):
        (self.repo / "a.py").write_text("import b\ndef alpha_entry():\n    return b.beta_helper()\n", encoding="utf-8")
        (self.repo / "b.py").write_text("def beta_helper():\n    return 42\n", encoding="utf-8")
        (self.repo / "service.go").write_text(
            'package main\nimport "example.com/app/store"\nfunc HandleReq() {}\n',
            encoding="utf-8",
        )
        (self.repo / "store.go").write_text("package store\nfunc LoadRow() {}\n", encoding="utf-8")
        (self.repo / ".env").write_text("API_KEY=alpha_entry_secret\n", encoding="utf-8")
        _git(self.repo, "add", "a.py", "b.py", "service.go", "store.go")
        _git(self.repo, "commit", "-q", "-m", "init")

        # Uncommitted edit to tracked file must be found by git grep fast path, .env must not.
        (self.repo / "b.py").write_text(
            "def beta_helper():\n    return 99  # unique_live_marker\n",
            encoding="utf-8",
        )
        with RepositoryMemory(self.repo, "dev", home=self.state) as mem:
            code_res = mem.search_code("unique_live_marker")
            self.assertEqual([h["path"] for h in code_res["items"]], ["b.py"])
            secret_res = mem.search_code("alpha_entry_secret")
            self.assertEqual(secret_res["items"], [])

            cache_db = self.state / "graph.sqlite3"
            g1 = build_symbol_graph(self.repo, cache_db=cache_db)
            self.assertEqual(g1["cache_hits"], 0)
            self.assertGreaterEqual(g1["parsed_files"], 4)
            self.assertIn("b.py", g1["imports"].get("a.py", []))

            # Second run should hit SQLite cache for all unchanged files!
            g2 = build_symbol_graph(self.repo, cache_db=cache_db)
            self.assertEqual(g2["parsed_files"], 0)
            self.assertGreaterEqual(g2["cache_hits"], 4)

            # Mutating only b.py should re-parse exactly 1 file.
            (self.repo / "b.py").write_text("def beta_helper():\n    return 100\n", encoding="utf-8")
            g3 = build_symbol_graph(self.repo, cache_db=cache_db)
            self.assertEqual(g3["parsed_files"], 1)
            self.assertGreaterEqual(g3["cache_hits"], 3)

    def test_session_event_log_isolation_search_and_forget(self):
        with RepositoryMemory(self.repo, "agent-a", home=self.state) as mem_a:
            ev = mem_a.log_event(
                "pytest failed with ConnectionRefusedError on port 5432",
                kind="command_error",
                session_id="sess-1",
            )
            self.assertGreater(ev["id"], 0)
            found = mem_a.search_events("ConnectionRefusedError")
            self.assertEqual(len(found["items"]), 1)
            self.assertEqual(found["items"][0]["session_id"], "sess-1")

            # Agent B cannot see Agent A's events.
            with RepositoryMemory(self.repo, "agent-b", home=self.state) as mem_b:
                self.assertEqual(mem_b.search_events("ConnectionRefusedError")["items"], [])

            deleted = mem_a.forget_events("sess-1")
            self.assertEqual(deleted, 1)
            self.assertEqual(mem_a.search_events("ConnectionRefusedError")["items"], [])

    def test_dream_consolidation_is_non_mutating_and_detects_all_categories(self):
        src = self.repo / "worker.py"
        src.write_text("def sync_jobs():\n    return 1\n", encoding="utf-8")
        _git(self.repo, "add", "worker.py")
        _git(self.repo, "commit", "-q", "-m", "init")

        with RepositoryMemory(self.repo, "ops", home=self.state) as mem:
            mem.remember("sync_jobs retries 3 times", files=["worker.py"], symbols=["sync_jobs"])
            mem.remember("Always enable strict retries for queue", files=[])
            mem.remember("Always enable strict retries for queue", files=[])  # duplicate
            mem.remember("Never enable strict retries for queue", files=[])  # contradiction
            mem.remember("Temporary debug note", scope="task", ttl_seconds=1)
            mem.remember("Check worker.py sync_jobs before deploy", files=[])  # unanchored candidate

            # Mutate worker.py so the first memory goes stale, and let task expire.
            src.write_text("def sync_jobs():\n    return 999\n", encoding="utf-8")
            time.sleep(1.1)

            before_count = mem.store.count_records(allowed_scopes=mem.scopes)
            md_out = self.base / "MEMORY.md"
            report = run_dream(mem, export_markdown_path=md_out)
            after_count = mem.store.count_records(allowed_scopes=mem.scopes)

            self.assertFalse(report["mutated"])
            self.assertEqual(before_count, after_count)
            self.assertEqual(len(report["expired_tasks"]), 1)
            self.assertEqual(len(report["stale"]), 1)
            self.assertGreaterEqual(len(report["duplicates"]), 1)
            self.assertGreaterEqual(len(report["contradictions"]), 1)
            self.assertGreaterEqual(len(report["unanchored_candidates"]), 1)
            self.assertTrue(md_out.exists())
            self.assertIn("SpecMem Consolidation Report", md_out.read_text(encoding="utf-8"))

    def test_install_hooks_and_new_cli_commands(self):
        (self.repo / "AGENTS.md").write_text("# Agents\nAlways run pytest before push.\n", encoding="utf-8")
        (self.repo / "mod.py").write_text("def compute():\n    return 1\n", encoding="utf-8")
        _git(self.repo, "add", "AGENTS.md", "mod.py")
        _git(self.repo, "commit", "-q", "-m", "init")

        # Dry-run writes nothing
        preview = install_hooks(self.repo, ["all"], agent="dev", dry_run=True)
        self.assertTrue(preview["dry_run"])
        self.assertFalse((self.repo / ".claude" / "settings.local.json").exists())

        # Apply writes all four harnesses cleanly
        applied = install_hooks(self.repo, ["all"], agent="dev", dry_run=False)
        self.assertFalse(applied["dry_run"])
        self.assertTrue((self.repo / ".claude" / "settings.local.json").exists())
        self.assertTrue((self.repo / ".codex" / "config.toml").exists())
        self.assertTrue((self.repo / ".cursor" / "mcp.json").exists())
        self.assertTrue((self.repo / ".antigravity" / "mcp.json").exists())

        # CLI smoke check for guidance, graph, dream, log-event, search-events
        for cmd in (
            ["guidance", "pytest"],
            ["graph", "--path", "mod.py"],
            ["dream"],
            ["log-event", "build passed cleanly", "--session", "s1"],
            ["search-events", "passed"],
        ):
            proc = subprocess.run(
                [sys.executable, "-m", "specmem.cli", "--repo", str(self.repo), "--agent", "dev", *cmd],
                env=self.env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIsInstance(json.loads(proc.stdout), dict)


        # Verify one-command install-hooks works without --agent flag (defaults to "default")
        one_cmd = subprocess.run(
            [sys.executable, "-m", "specmem.cli", "--repo", str(self.repo), "install-hooks"],
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(one_cmd.stdout)["agent"], "default")

    def test_mcp_propose_auto_downgrades_task_local_phrases_to_task_scope(self):
        rows = [
            {"method": "initialize", "id": 1},
            {"method": "notifications/initialized"},
            {
                "method": "tools/call",
                "id": 2,
                "params": {
                    "name": "propose",
                    "arguments": {
                        "text": "Just for this PR skip the migration check",
                    },
                },
            },
        ]
        wire = "".join(json.dumps(dict(r, jsonrpc="2.0")) + "\n" for r in rows)
        subprocess.run(
            [sys.executable, "-m", "specmem.mcp", "--repo", str(self.repo), "--agent", "mcp-guard"],
            input=wire,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        with RepositoryMemory(self.repo, "mcp-guard", home=self.state) as mem:
            records = mem.store.list_records(allowed_scopes=mem.scopes)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["record"]["scope"], "task")
            self.assertIn("expires_at", records[0]["record"]["metadata"])


if __name__ == "__main__":
    unittest.main()
