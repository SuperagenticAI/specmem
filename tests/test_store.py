import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from specmem import EvidenceRef, RelationLink, ScopePermissionError, SpecMemStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_repository_binding(self):
        path = self.root / "memory.db"
        with SpecMemStore(path, repo_id="a") as store:
            with self.assertRaises(ScopePermissionError):
                store.remember("wrong", scope="agent", owner_id="x", repo_id="b")
        with self.assertRaises(ScopePermissionError):
            SpecMemStore(path, repo_id="b")

    def test_scope_and_correction(self):
        with SpecMemStore(self.root / "memory.db", repo_id="a") as store:
            entry = store.remember("use oldParser", scope="agent", owner_id="alice")
            self.assertFalse(store.recall("oldParser", allowed_scopes=[("agent", "bob")]).items)
            scopes = [("agent", "alice")]
            new = store.correct(
                entry.id,
                expected_revision=entry.revision,
                new_text="use newParser",
                allowed_scopes=scopes,
            )
            self.assertEqual(
                store.recall("newParser", allowed_scopes=scopes).items[0].record.id,
                new.id,
            )
            old_hits = store.recall("oldParser", allowed_scopes=scopes).items
            self.assertNotIn(entry.id, [hit.record.id for hit in old_hits])

    def test_replay_reopen_and_forget(self):
        tmp_path = self.root
        db_path = tmp_path / "specmem" / "repo.sqlite3"
        scopes = (("agent", "sa_atlas"),)

        store = SpecMemStore(db_path, repo_id="repo_1")
        try:
            caps = store.capabilities()
            assert caps["lancedb_free"] is True
            assert caps["secure_delete"] is True
            assert caps["local"] is True

            rec_a = store.remember(
                "parseHTTPResponse reads retry_after in seconds for API v2 clients.",
                scope="agent",
                owner_id="sa_atlas",
                kind="decision",
                source_key="evt:a",
                evidence=(
                    EvidenceRef(
                        file_paths=("src/http/parser.py",),
                        symbols=("parseHTTPResponse", "retry_after"),
                    ),
                ),
            )
            rec_b = store.remember(
                "Run checkout smoke tests with fixture generator before merging.",
                scope="agent",
                owner_id="sa_atlas",
                kind="procedure",
                source_key="evt:b",
                links=(RelationLink(target_id=rec_a.id, relation="derived_from"),),
            )
            assert rec_a is not None and rec_b is not None

            # Idempotent replay on source_key must not duplicate.
            replay_b = store.remember(
                "Run checkout smoke tests with fixture generator before merging.",
                scope="agent",
                owner_id="sa_atlas",
                kind="procedure",
                source_key="evt:b",
            )
            assert replay_b is not None and replay_b.id == rec_b.id
            assert store.count_records(allowed_scopes=scopes) == 2
        finally:
            store.close()

        # Reopen from disk and confirm incremental batch A + B both survived.
        with SpecMemStore(db_path, repo_id="repo_1") as reopened:
            assert reopened.count_records(allowed_scopes=scopes) == 2
            for term in ("parseHTTPResponse", "HTTP", "retry_after", "retry", "v2"):
                hit = reopened.recall(term, allowed_scopes=scopes, limit=3)
                assert any(item.record.id == rec_a.id for item in hit.items), f"missed {term}"

            # Export before forgetting so we can verify anti-resurrection on re-import.
            exported = reopened.export_portable(allowed_scopes=scopes)
            assert exported["record_count"] == 2

            # Reject invalid / ambiguous forget inputs without mutating state.
            for bad in ("", "   ", "mem_", "missing"):
                receipt = reopened.forget(bad, allowed_scopes=scopes)
                assert receipt.forgotten is False
            assert reopened.count_records(allowed_scopes=scopes) == 2

            # Forget rec_a -> removes rec_a AND its derived_from child rec_b.
            secret_token = "parseHTTPResponse"
            receipt = reopened.forget(rec_a.id, allowed_scopes=scopes, suppress=True)
            assert receipt.forgotten is True
            assert set(receipt.removed_ids) == {rec_a.id, rec_b.id}
            assert reopened.count_records(allowed_scopes=scopes) == 0
            assert reopened.recall("parseHTTPResponse", allowed_scopes=scopes).items == ()

            # Replaying suppressed source_key must NOT resurrect forgotten memory.
            assert (
                reopened.remember(
                    "parseHTTPResponse reads retry_after in seconds for API v2 clients.",
                    scope="agent",
                    owner_id="sa_atlas",
                    source_key="evt:a",
                )
                is None
            )

        # Confirm forgotten text is not retained in the on-disk SQLite file (secure_delete=ON).
        raw_bytes = db_path.read_bytes()
        assert secret_token.encode("utf-8") not in raw_bytes
