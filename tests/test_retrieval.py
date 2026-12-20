import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from specmem import RepositoryMemory
from specmem.backends import BACKENDS
from specmem.mcp import handle
from specmem.vectors import Vectors, _directory


def embed(texts):
    return [[1, 0] if "refund" in t or "reimburse" in t else [0, 1] for t in texts]


class Retrieval(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.home = Path(tmp.name) / "state"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.src = self.repo / "payments.py"
        self.src.write_text("def refund(): return 1")
        self.track()

    def track(self):
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)

    def open(self, vectors=None, agent="a"):
        return RepositoryMemory(self.repo, agent, home=self.home, vectors=vectors)

    def test_live(self):
        (self.repo / "a.py").write_text("refund()")
        (self.repo / "secrets.py").write_text("def refund(): return 42")
        (self.repo / "alias.py").symlink_to(self.repo / "secrets.py")
        self.track()
        (self.repo / "scratch.py").write_text("def refund(): return 7")
        with self.open() as m:
            self.assertEqual(
                [h["path"] for h in m.search_code("refund")["items"]], ["payments.py", "a.py"]
            )
            self.src.write_text("def refund(): return 2")
            self.assertIn("return 2", m.search_code("refund")["items"][0]["snippet"])
            self.src.unlink()
            self.assertEqual(len(m.search_code("refund")["items"]), 1)
            self.assertFalse(m.search_code("refund", max_bytes=1)["items"])
            request = dict(
                jsonrpc="2.0",
                id=1,
                method="tools/call",
                params=dict(name="search_code", arguments=dict(query="refund")),
            )
            self.assertIn("error", handle(m, request))
            self.assertIn("a.py", str(handle(m, request, code=True)))
            self.assertFalse(_directory(m).exists())

    def test_stale_and_scope(self):
        with self.open(agent="b") as other:
            secret = other.remember("refund private")
        with self.open(Vectors("model", embed)) as m:
            proposal = m.remember("refund pending", propose=True)
            row = m.remember("refund invoices", files=["payments.py"])
            self.assertEqual(m.index_vectors()["indexed"], 1)
            self.assertTrue(m.index_vectors()["reused"])
            self.assertEqual(m.recall("reimburse").items[0].record.id, row.id)
            self.assertFalse(
                m.store.recall(
                    "reimburse",
                    allowed_scopes=m.scopes,
                    semantic_ids=[secret.id, proposal.id],
                    semantic_generation=m.store.generation(),
                ).items
            )
            self.src.write_text("def refund(): return 2")
            self.assertFalse(m.recall("reimburse").items)
            m.correct(row.id, 1, "do something else")
            self.assertFalse(m.recall("reimburse").items)
            self.assertFalse(list(_directory(m).glob("index-*")))

    def test_fallback(self):
        def fail(texts):
            raise ImportError("missing model")

        with self.open(Vectors("model", embed)) as m:
            m.remember("refund invoices")
            m.index_vectors()
        with self.open(Vectors("model", fail)) as m:
            with self.assertWarns(RuntimeWarning):
                self.assertTrue(m.recall("invoices").items)
            m.remember("next change")
            self.assertFalse(m.recall("reimburse").items)
            self.assertTrue(m.recall("invoices").items)

    def test_disk(self):
        for backend in os.getenv("SPECMEM_TEST_BACKENDS", "flat").split(","):
            with self.subTest(backend=backend):
                config = Vectors("fixture", embed, BACKENDS[backend])
                with self.open(config, backend) as m:
                    row = m.remember("refund invoices")
                    m.remember("other content")
                    self.assertEqual(m.index_vectors()["indexed"], 2)
                with self.open(config, backend) as m:
                    hits = m.recall("reimburse").items
                    self.assertEqual([r.record.id for r in hits], [row.id])
                    self.assertIn("semantic", hits[0].match_reasons)
                with self.open(None, backend) as m:
                    self.assertTrue(m.forget(row.id, 1).forgotten)
                    self.assertFalse(list(_directory(m).glob("index-*")))

    def test_forget_during_embedding(self):
        with self.open() as other:
            row = other.remember("refund invoices")

            def concurrent(texts):
                other.forget(row.id, 1)
                return embed(texts)

            with self.open(Vectors("fixture", concurrent)) as m:
                with self.assertRaisesRegex(ValueError, "Memory changed"):
                    m.index_vectors()
                self.assertFalse(list(_directory(m).glob("index-*")))
                self.assertFalse(m.recall("refund").items)

    def test_rebuild_and_empty(self):
        with self.open(Vectors("fixture", embed)) as m:
            self.assertEqual(m.index_vectors()["indexed"], 0)
            m.remember("refund invoices")
            m.index_vectors()
            m.remember("other policy")
            self.assertFalse(m.recall("reimburse").items)
            self.assertEqual(m.index_vectors()["indexed"], 2)
            self.assertEqual(len(m.recall("reimburse").items), 1)
            self.assertEqual(len(list(_directory(m).glob("index-*"))), 1)

    def test_parent_link_and_rename(self):
        folder = self.repo / "src"
        folder.mkdir()
        self.src.rename(folder / "lib.py")
        self.track()
        with self.open() as m:
            self.assertEqual(m.search_code("refund")["items"][0]["path"], "src/lib.py")
            folder.rename(self.repo.parent / "outside")
            folder.symlink_to(self.repo.parent / "outside", target_is_directory=True)
            self.assertFalse(m.search_code("refund")["items"])
