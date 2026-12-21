"""Regression tests verifying SpecMem recall ranking is invariant to random record UUIDs."""

from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import patch

from specmem.core import SpecMemStore


def _build_and_query(tmp_path: Path, uuid_ints: list[int]) -> list[str]:
    it = iter(uuid_ints)
    with patch("specmem.core.uuid.uuid4", side_effect=lambda: uuid.UUID(int=next(it))):
        store = SpecMemStore(tmp_path / "specmem.db")
        try:
            for i in range(12):
                store.remember(
                    f"Rule {i:02d}: shared_symbol handler expects normalized payload variant_{i:02d}",
                    scope="repo",
                    owner_id="repo:demo",
                    repo_id="repo:demo",
                    source_key=f"src:rule:{i:02d}",
                )
            res = store.recall(
                "shared_symbol handler normalized payload",
                allowed_scopes=[("repo", "repo:demo")],
                limit=8,
            )
            return [h.record.text for h in res.items]
        finally:
            store.close()


def test_recall_order_invariant_to_uuid_stream(tmp_path: Path) -> None:
    ascending_uuids = [(1000 + i) << 64 for i in range(50)]
    descending_uuids = [(999999999 - i) << 64 for i in range(50)]
    shuffled_uuids = [(777777 ^ (i * 2654435761)) << 64 for i in range(50)]

    r1 = _build_and_query(tmp_path / "run_asc", ascending_uuids)
    r2 = _build_and_query(tmp_path / "run_desc", descending_uuids)
    r3 = _build_and_query(tmp_path / "run_shuf", shuffled_uuids)

    assert len(r1) == 8
    assert r1 == r2 == r3
