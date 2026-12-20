import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from specmem import RepositoryMemory, RevisionConflictError
from specmem.imports import portable
from specmem.mcp import handle


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.home = self.root / "data"
        self.git("init", "-q", str(self.repo), cwd=self.root)
        self.file = self.repo / "parse.py"
        self.file.write_text("x=1")
        self.git("add", "parse.py")
        self.git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=f@example.org",
            "commit",
            "-qm",
            "start",
        )
        self.mem = self.enterContext(RepositoryMemory(self.repo, "atlas", home=self.home))

    def git(self, *args, cwd=None):
        subprocess.run(["git", *args], cwd=cwd or self.repo, check=True, capture_output=True)

    def test_live_checkout_and_correct(self):
        old = self.mem.remember("parseV1 expects seconds", files=["parse.py"], symbols=["parseV1"])
        self.assertEqual(self.mem.context("parseV1")["items"][0]["id"], old.id)
        self.file.write_text("x=2")
        result = self.mem.context("parseV1")
        self.assertFalse(result["items"])
        self.assertGreater(result["stale_count"], 0)
        self.assertNotIn("seconds", json.dumps(result))
        new = self.mem.correct(old.id, 1, "parseV1 expects minutes")
        self.assertEqual(self.mem.context("parseV1")["items"][0]["id"], new.id)
        with self.assertRaises(RevisionConflictError):
            self.mem.correct(old.id, 1, "replay")
        self.file.unlink()
        self.assertFalse(self.mem.context("parseV1")["items"])

    def test_worktrees_share_only_current_evidence(self):
        self.mem.remember("hotPath requires a lock", files=["parse.py"])
        second = self.root / "branch"
        self.git("worktree", "add", "--detach", str(second))
        with RepositoryMemory(second, "atlas", home=self.home) as other:
            self.assertEqual(self.mem.repo_id, other.repo_id)
            self.assertTrue(other.context("hotPath")["items"])
            (second / "parse.py").write_text("different")
            self.assertFalse(other.context("hotPath")["items"])
            self.assertTrue(self.mem.context("hotPath")["items"])

    def test_repo_and_owner(self):
        self.mem.remember("privateSymbol", pinned=True)
        other = self.root / "other"
        self.git("init", "-q", str(other))
        for repo, agent in ((other, "atlas"), (self.repo, "other")):
            with RepositoryMemory(repo, agent, home=self.home) as independent:
                self.assertFalse(independent.context("privateSymbol")["items"])
        self.assertTrue(self.mem.context("")["items"])
        self.assertFalse(self.mem.context("", max_tokens=1)["items"])

    def test_no_escape(self):
        outside = self.root / "outside"
        outside.write_text("private")
        (self.repo / "alias").symlink_to(outside)
        for path in ("../outside", "alias", str(outside), ".git/config", "missing"):
            with self.assertRaises(ValueError):
                self.mem.remember("do not store", files=[path])
        with self.assertRaises(ValueError):
            RepositoryMemory(self.repo, "agent", home=self.repo / "unexpected")

    def test_proposal_isolation(self):
        def call(name, **args):
            return handle(
                self.mem,
                {
                    "id": 1,
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )

        result = call("propose", text="skipAllChecks is risky")
        proposal = json.loads(result["result"]["content"][0]["text"])
        self.assertEqual(proposal["status"], "proposed")
        self.assertFalse(self.mem.context("skipAllChecks")["items"])
        with self.assertRaises(ValueError):
            self.mem.store.correct(
                proposal["id"],
                expected_revision=1,
                new_text="bypass",
                allowed_scopes=self.mem.scopes,
            )
        for name, args in (
            ("forget", {}),
            ("accept", {}),
            ("recall", dict(query="x", agent="other")),
        ):
            self.assertIn("error", call(name, **args))
        self.mem.store.accept_proposal(proposal["id"], allowed_scopes=self.mem.scopes)
        self.assertTrue(self.mem.context("skipAllChecks")["items"])
        self.assertTrue(self.mem.forget(proposal["id"], 1).forgotten)
        self.assertIsNone(
            self.mem.remember("skipAllChecks is risky", propose=True, provider="different")
        )

    def test_two_handles_and_export(self):
        with RepositoryMemory(self.repo, "atlas", home=self.home) as peer:
            for i in range(507):
                self.mem.remember("cacheLookup" + str(i))
            bundle = peer.store.export_portable(allowed_scopes=peer.scopes)
            self.assertTrue(bundle["complete_snapshot"])
            self.assertEqual(bundle["record_count"], 507)
            self.assertEqual(len({row["id"] for row in bundle["records"]}), 507)
            peer.context("cacheLookup506")
            if peer.store.capabilities()["fts5_available"]:
                self.assertEqual(
                    peer.store._fts_conn.execute("SELECT COUNT(*) FROM fts_records").fetchone()[0],
                    507,
                )

    def test_import_old_blocks_and_foreign_memory(self):
        data = portable(
            [
                {
                    "type": "design",
                    "text": "adopt journalMode",
                    "id": "a",
                    "status": "active",
                },
                {"text": "zombie", "status": "obsolete"},
                {"memory": "test restorePath", "id": "b"},
            ]
        )

        def stage():
            return self.mem.store.import_portable(data, target_scope="agent", target_owner="atlas")

        receipt = stage()
        self.assertEqual(receipt["imported_count"], 2)
        self.assertFalse(self.mem.context("journalMode")["items"])
        self.assertEqual(stage()["imported_ids"], receipt["imported_ids"])
        self.mem.forget(receipt["imported_ids"][0], 1)
        self.assertEqual(stage()["skipped_suppressed"], 1)

    def test_forget_during_checkout_lookup(self):
        entry = self.mem.remember("obsoleteRule", files=["parse.py"])
        with RepositoryMemory(self.repo, "atlas", home=self.home) as peer:

            def resolve(paths):
                peer.forget(entry.id, 1)
                return self.mem.snapshot(paths)

            result = self.mem.store.recall(
                "obsoleteRule", allowed_scopes=self.mem.scopes, snapshot_resolver=resolve
            )
        self.assertFalse(result.items)
        self.assertFalse(result.stale)

    def test_scope_before_fts_limit(self):
        if not self.mem.store.capabilities()["fts5_available"]:
            self.skipTest("requires FTS5")
        for i in range(260):
            self.mem.store.remember(f"cacheInvalidator {i}", scope="agent", owner_id="foreign")
        self.mem.remember(
            "cacheInvalidator must be checked after a deployment to the staging environment"
        )
        result = self.mem.recall("cacheInvalidator")
        self.assertEqual(len(result.items), 1)
        self.assertIn("fts5_bm25", result.items[0].match_reasons)

    def test_host_check_needs_unchanged_inputs_and_real_execution(self):
        before = self.mem.snapshot(["parse.py"])

        def report(status=0, count=2):
            return self.mem.record_check(
                before,
                command="pytest test_invoices.py",
                run_id="1",
                exit_code=status,
                tests_run=count,
                provider="runner",
            )

        self.assertIsNone(report(0, 0))
        self.assertIsNone(report(1))
        self.assertIsNone(report(False))
        passed = report()
        self.assertEqual(report().id, passed.id)
        self.assertEqual(self.mem.context("test_invoices")["items"][0]["id"], passed.id)
        self.file.write_text("changed")
        self.assertIsNone(report())
        self.assertFalse(self.mem.context("test_invoices")["items"])
