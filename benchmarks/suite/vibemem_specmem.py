"""Official VibeMemBench `MemorySystem` plugin for SpecMem `1.0.0b2`.

Drop this file into `VibeMemBench/scripts/memory_systems/specmem.py` to run:
    python scripts/run_memory.py --method specmem ...

Implements the exact VibeMemBench contract (`MemoryScope`, `HistorySession`,
`RetrievedMemory`), using `specmem.core.SpecMemStore` (isolated per `scope.user_id`)
with zero third-party dependencies and strict cross-scope isolation.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from memory_interface import HistorySession, MemoryScope, MemorySystem, RetrievedMemory


def _extract_trajectory_memories(session: HistorySession) -> List[str]:
    """Extract compact, high-signal command/reasoning/submission memories from a mini-swe-agent trajectory."""
    memories: List[str] = []
    messages = session.messages or []
    tool_outputs: Dict[str, str] = {}
    for msg in messages:
        if msg.get("role") == "tool" and msg.get("tool_call_id"):
            extra = msg.get("extra") or {}
            raw_out = str(extra.get("raw_output") or msg.get("content") or "").strip()
            rc = extra.get("returncode")
            tool_outputs[str(msg["tool_call_id"])] = f"[exit={rc}] {raw_out[:600]}" if rc is not None else raw_out[:600]

    for msg in messages:
        role = msg.get("role")
        extra = msg.get("extra") or {}
        if role == "exit" or extra.get("submission"):
            sub = str(extra.get("submission") or msg.get("content") or "").strip()
            if sub:
                memories.append(f"Final patch/submission ({session.session_id}):\n{sub[:1200]}")
            continue
        if role == "assistant":
            reasoning = str(msg.get("reasoning_content") or msg.get("content") or "").strip()
            actions = extra.get("actions") or []
            cmd_parts: List[str] = []
            for act in actions:
                if isinstance(act, dict) and act.get("command"):
                    cmd_parts.append(str(act["command"]).strip())
            out_parts: List[str] = []
            for tc in msg.get("tool_calls") or ():
                if isinstance(tc, dict):
                    fn = tc.get("function") or {}
                    if fn.get("arguments"):
                        cmd_parts.append(str(fn["arguments"])[:300])
                    tid = str(tc.get("id") or "")
                    if tid in tool_outputs:
                        out_parts.append(tool_outputs[tid])
            piece_parts: List[str] = []
            if reasoning:
                piece_parts.append(reasoning[:500])
            if cmd_parts:
                piece_parts.append("CMD: " + " ; ".join(cmd_parts[:3])[:400])
            if out_parts:
                piece_parts.append("OUT: " + " | ".join(out_parts[:2])[:400])
            if piece_parts:
                memories.append("\n".join(piece_parts)[:1200])
    return memories


class SpecMemVibeMemSystem(MemorySystem):
    """SpecMem `1.0.0b2` implementation of the VibeMemBench `MemorySystem` contract."""

    def __init__(self) -> None:
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="vmb-specmem-"))
        self._stores: Dict[str, Any] = {}

    def _get_store(self, scope: MemoryScope):
        from specmem.core import SpecMemStore

        store = self._stores.get(scope.user_id)
        if store is None:
            safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in scope.user_id)[:120]
            store = SpecMemStore(self._tmp_dir / f"{safe_name}.sqlite3", repo_id=scope.repo_dirname)
            self._stores[scope.user_id] = store
        return store

    def add(self, session: HistorySession, *, scope: MemoryScope) -> None:
        store = self._get_store(scope)
        extracted = _extract_trajectory_memories(session)
        for idx, text in enumerate(extracted):
            store.remember(
                text,
                scope="agent",
                owner_id=scope.user_id,
                kind="observation",
                status="accepted",
                verification="user_confirmed",
                source_key=f"{session.session_id}:{idx}",
                metadata={"source_session_id": session.session_id},
            )

    def search(self, query: str, *, scope: MemoryScope, top_k: int = 5) -> List[RetrievedMemory]:
        store = self._get_store(scope)
        res = store.recall(
            query,
            allowed_scopes=(("agent", scope.user_id),),
            limit=max(1, int(top_k)),
            max_tokens=1200,
        )
        out: List[RetrievedMemory] = []
        for hit in res.items:
            meta = hit.record.metadata or {}
            out.append(
                RetrievedMemory(
                    id=hit.record.id,
                    content=hit.record.text,
                    score=float(hit.score),
                    created_at=hit.record.created_at,
                    source_session_id=str(meta.get("source_session_id") or ""),
                )
            )
        return out

    def count(self) -> int:
        return sum(
            int(store.count_records(allowed_scopes=(("agent", uid),)))
            for uid, store in self._stores.items()
        )

    def close(self) -> None:
        for s in self._stores.values():
            s.close()
        self._stores.clear()
        shutil.rmtree(self._tmp_dir, ignore_errors=True)


MEMORY_SYSTEM = SpecMemVibeMemSystem
