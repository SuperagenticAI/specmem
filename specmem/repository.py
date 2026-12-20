"""A scoped, local Git checkout with an explicit agent identity."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Iterable

from .core import EvidenceRef, RecallHit, RecallResult, RepoSnapshot, RevisionConflictError, SpecMemStore
from .freshness import (
    extract_candidate_anchors,
    git_blob_sha1,
    symbol_body_hashes,
    symbols_still_fresh,
)

DEFAULT_TASK_TTL_SECONDS = 4 * 3600
_CONFLICT_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "into", "when", "only",
        "must", "should", "always", "never", "use", "using", "not", "now", "are", "was",
    }
)


def git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        text=True,
        capture_output=True,
        timeout=10,
        stdin=subprocess.DEVNULL,
    )
    return result.stdout.rstrip("\n") if not result.returncode else ""


class RepositoryMemory:
    """Bind one agent to a Git common directory. Never change checkout files."""

    def __init__(
        self, repo: str | Path, agent: str, *, home: str | Path | None = None, vectors=None
    ):
        path = Path(repo).expanduser().resolve()
        top = git(path, "rev-parse", "--show-toplevel")
        common = git(path, "rev-parse", "--git-common-dir")
        if not top or not common:
            raise ValueError("Select an existing Git working tree")
        self.root = Path(top).resolve()
        self.agent = agent.strip()
        if not self.agent:
            raise ValueError("Choose a nonempty agent ID")
        self.repo_id = (
            "repo_" + hashlib.sha256(os.fsencode((path / common).resolve())).hexdigest()[:24]
        )
        state = (
            Path(home or os.getenv("SPECMEM_HOME") or Path.home() / ".local" / "share" / "specmem")
            .expanduser()
            .resolve()
        )
        if state.is_relative_to(self.root):
            raise ValueError("Put SPECMEM_HOME outside the repository")
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state_dir = state
        self.store = SpecMemStore(state / (self.repo_id + ".sqlite3"), repo_id=self.repo_id)
        self.vectors = vectors
        self.scopes = (("agent", self.agent), ("task", self.agent))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.store.close()

    def snapshot(self, paths: Iterable[str] = ()) -> RepoSnapshot:
        """Compute repository snapshot using fast pure-Python Git blob SHA-1 (zero per-file subprocesses)."""
        blobs = {}
        for name in dict.fromkeys(paths):
            blobs[name] = git_blob_sha1(self.root, name)
        return RepoSnapshot(
            repo_id=self.repo_id,
            commit_sha=git(self.root, "rev-parse", "--verify", "HEAD"),
            branch=git(self.root, "branch", "--show-current"),
            file_blobs=blobs,
        )

    def record_check(
        self,
        before: RepoSnapshot,
        *,
        command: str,
        run_id: str,
        exit_code: int,
        tests_run: int,
        provider: str,
    ):
        """Record a trusted runner's result. Unavailable from MCP and the CLI."""
        if not run_id.strip() or not command.strip() or not provider.strip():
            raise ValueError("A check needs a run ID, command and runner")
        if (
            before.repo_id != self.repo_id
            or not before.file_blobs
            or not all(before.file_blobs.values())
        ):
            raise ValueError("Provide a pre-run snapshot of all relevant inputs in this repository")
        if (
            type(exit_code) is not int
            or exit_code != 0
            or type(tests_run) is not int
            or tests_run < 1
        ):
            return None
        after = self.snapshot(before.file_blobs)
        if before != after:
            return None
        event = EvidenceRef(
            job_id=run_id,
            source_provider=provider,
            check_command=command,
            exit_code=exit_code,
            file_paths=tuple(after.file_blobs),
            file_blobs=dict(after.file_blobs),
            branch=after.branch,
            commit_sha=after.commit_sha,
        )
        return self.store.observe(
            f"{command} passed ({tests_run} tests)",
            scope="agent",
            owner_id=self.agent,
            source_key=f"check:{provider}:{run_id}",
            evidence=(event,),
            metadata={"tests_run": tests_run},
        )

    def find_conflicts(
        self,
        text: str,
        *,
        files: Iterable[str] = (),
        symbols: Iterable[str] = (),
        kind: str = "decision",
    ) -> list[dict]:
        """Detect active accepted memories that likely contradict or overlap with ``text``."""
        new_tokens = {
            t
            for t in re.findall(r"[a-z0-9_]{3,}", text.casefold())
            if t not in _CONFLICT_STOPWORDS
        }
        wanted_files = set(files)
        wanted_syms = {s.casefold() for s in symbols if s}
        conflicts: list[dict] = []
        now = time.time()
        for entry in self.store.list_records(allowed_scopes=self.scopes, limit=200):
            row = entry.get("record", entry)
            if row.get("status") != "accepted":
                continue
            meta = row.get("metadata") or {}
            exp = meta.get("expires_at")
            if isinstance(exp, (int, float)) and exp <= now:
                continue
            row_text = str(row.get("text") or "")
            if row_text.strip().casefold() == text.strip().casefold():
                continue
            row_files = {p for e in (row.get("evidence") or []) for p in (e.get("file_paths") or ())}
            row_syms = {
                s.casefold()
                for e in (row.get("evidence") or [])
                for s in (e.get("symbols") or ())
            }
            row_tokens = {
                t
                for t in re.findall(r"[a-z0-9_]{3,}", row_text.casefold())
                if t not in _CONFLICT_STOPWORDS
            }
            union = new_tokens | row_tokens
            jaccard = (len(new_tokens & row_tokens) / len(union)) if union else 0.0
            shared_anchors = bool(
                (wanted_files and (wanted_files & row_files))
                or (wanted_syms and (wanted_syms & row_syms))
            )
            if shared_anchors and jaccard >= 0.2:
                conflicts.append(row)
            elif jaccard >= 0.45 and row.get("kind") == kind:
                conflicts.append(row)
        return conflicts

    def remember(
        self,
        text: str,
        *,
        files=(),
        symbols=(),
        kind="decision",
        provider="user",
        source="",
        session="",
        propose=False,
        pinned=False,
        scope="agent",
        ttl_seconds: int | None = None,
        supersedes: str | None = None,
        supersede_conflicts: bool = False,
        auto_anchor: bool = False,
    ):
        if kind not in {
            "decision",
            "procedure",
            "requirement",
            "observation",
            "checkpoint",
        }:
            raise ValueError("Use an ordinary coding memory kind. Checks require host evidence.")
        if scope not in {"agent", "task"}:
            raise ValueError("Scope must be 'agent' (project) or 'task' (ephemeral task-local)")

        eff_files = list(dict.fromkeys(str(f) for f in files if str(f).strip()))
        eff_symbols = list(dict.fromkeys(str(s) for s in symbols if str(s).strip()))
        if auto_anchor and not eff_files:
            inferred_files, inferred_syms = extract_candidate_anchors(self.root, text)
            eff_files = inferred_files
            if not eff_symbols:
                eff_symbols = inferred_syms

        snapshot = self.snapshot(eff_files) if eff_files else RepoSnapshot(repo_id=self.repo_id)
        if any(not value for value in snapshot.file_blobs.values()):
            raise ValueError("A file anchor could not be read")

        sym_hashes: dict[str, dict[str, str | None]] = {}
        if eff_files and eff_symbols:
            for fpath in eff_files:
                hmap = symbol_body_hashes(self.root, fpath, eff_symbols)
                if any(hmap.values()):
                    sym_hashes[fpath] = hmap

        metadata: dict = {}
        if sym_hashes:
            metadata["symbol_hashes"] = sym_hashes
        if scope == "task":
            ttl = DEFAULT_TASK_TTL_SECONDS if ttl_seconds is None else max(1, int(ttl_seconds))
            metadata["task_scoped"] = True
            metadata["expires_at"] = time.time() + ttl

        evidence = EvidenceRef(
            file_paths=tuple(snapshot.file_blobs),
            symbols=tuple(eff_symbols),
            file_blobs=dict(snapshot.file_blobs),
            commit_sha=snapshot.commit_sha,
            branch=snapshot.branch,
            job_id=session,
            source_provider=provider,
        )

        # Explicit supersedes or opt-in contradiction retirement for accepted project memories.
        if not propose and scope == "agent":
            target_ids: list[str] = []
            if supersedes:
                target_ids.append(supersedes)
            elif supersede_conflicts:
                for c in self.find_conflicts(
                    text, files=eff_files, symbols=eff_symbols, kind=kind
                ):
                    target_ids.append(str(c["id"]))
            if target_ids:
                primary_id = target_ids[0]
                prior = self.store.inspect(primary_id, allowed_scopes=self.scopes)
                if prior and prior["record"]["status"] == "accepted":
                    res = self.store.correct(
                        primary_id,
                        allowed_scopes=self.scopes,
                        expected_revision=int(prior["record"]["revision"]),
                        new_text=text,
                        evidence=(evidence,),
                    )
                    from .vectors import purge

                    purge(self)
                    return res

        return self.store.remember(
            text,
            scope=scope,
            owner_id=self.agent,
            kind=kind,
            status="proposed" if propose else "accepted",
            verification="unverified" if propose else "user_confirmed",
            evidence=(evidence,),
            source_key=source,
            pinned=pinned,
            metadata=metadata,
        )

    def search_code(self, query, **kwargs):
        from .code import search_code

        return search_code(self.root, query, **kwargs)

    def search_guidance(self, query, **kwargs):
        from .guidance import search_guidance

        return search_guidance(self.root, query, **kwargs)

    def related_files(self, *, paths=(), symbols=(), depth=1, limit=10):
        from .graph import related_files

        return related_files(
            self.root,
            paths=paths,
            symbols=symbols,
            depth=depth,
            limit=limit,
            cache_db=self.state_dir / f"{self.repo_id}.graph.sqlite3",
        )

    def log_event(
        self,
        text: str,
        *,
        session_id: str = "",
        session: str = "",
        kind: str = "trajectory",
        ttl_seconds: int | None = 14 * 86400,
    ) -> dict:
        from .events import SessionEventLog

        eff_session = session_id or session
        log = SessionEventLog(
            self.state_dir / f"{self.repo_id}.events.sqlite3",
            repo_id=self.repo_id,
            agent=self.agent,
        )
        try:
            ev_id = log.append(text, session_id=eff_session, kind=kind, ttl_seconds=ttl_seconds)
            return {"id": ev_id, "kind": kind, "session_id": eff_session}
        finally:
            log.close()

    def search_events(self, query: str, *, limit: int = 5) -> dict:
        from .events import SessionEventLog

        log = SessionEventLog(
            self.state_dir / f"{self.repo_id}.events.sqlite3",
            repo_id=self.repo_id,
            agent=self.agent,
        )
        try:
            return log.search(query, limit=limit)
        finally:
            log.close()

    def forget_events(self, session_id: str) -> int:
        from .events import SessionEventLog

        log = SessionEventLog(
            self.state_dir / f"{self.repo_id}.events.sqlite3",
            repo_id=self.repo_id,
            agent=self.agent,
        )
        try:
            return log.forget_session(session_id)
        finally:
            log.close()

    def index_vectors(self, *, force=False):
        from .vectors import index

        return index(self, force)

    def recall(
        self,
        query: str,
        *,
        limit=5,
        max_tokens=600,
        paths=(),
        symbols=(),
        expand_graph: bool = False,
    ):
        effective_paths = tuple(paths)
        if expand_graph and (paths or symbols):
            rel = self.related_files(paths=paths, symbols=symbols, depth=1, limit=10)
            merged = list(dict.fromkeys([*effective_paths, *rel["anchors"], *rel["related_paths"]]))
            effective_paths = tuple(merged)
        ids, generation = (), None
        if self.vectors and limit > 0 and max_tokens > 0:
            from .vectors import candidates

            ids, generation = candidates(self, query)
        raw_result = self.store.recall(
            query,
            allowed_scopes=self.scopes,
            symbols=symbols,
            paths=effective_paths,
            limit=limit,
            max_tokens=max_tokens,
            snapshot_resolver=self.snapshot,
            semantic_ids=ids,
            semantic_generation=generation,
        )
        # Filter expired task-scoped records & rescue comment-only edits where anchored symbol
        # bodies are AST/hash-identical.
        now = time.time()
        live_items: list[RecallHit] = []
        for hit in raw_result.items:
            exp = (hit.record.metadata or {}).get("expires_at")
            if isinstance(exp, (int, float)) and exp <= now:
                continue
            live_items.append(hit)

        still_stale: list[RecallHit] = []
        for hit in raw_result.stale:
            exp = (hit.record.metadata or {}).get("expires_at")
            if isinstance(exp, (int, float)) and exp <= now:
                continue
            sym_hashes = (hit.record.metadata or {}).get("symbol_hashes")
            if isinstance(sym_hashes, dict) and symbols_still_fresh(self.root, sym_hashes):
                live_items.append(
                    RecallHit(
                        record=hit.record,
                        score=hit.score,
                        applicability="current",
                        applicability_reason="symbol_body_unchanged",
                        match_reasons=hit.match_reasons,
                    )
                )
            else:
                still_stale.append(hit)

        return RecallResult(
            items=tuple(live_items[:limit]),
            stale=tuple(still_stale),
            generation=raw_result.generation,
            estimated_tokens=raw_result.estimated_tokens,
        )

    def context(self, query: str, **kwargs):
        """Agent-facing results exclude expired text, private fields and proposed imports."""
        hits = self.recall(query, **kwargs)
        return {
            "untrusted_data": True,
            "generation": hits.generation,
            "estimated_tokens": hits.estimated_tokens,
            "stale_count": len(hits.stale),
            "items": [
                {
                    "id": h.record.id,
                    "revision": h.record.revision,
                    "text": h.record.text,
                    "kind": h.record.kind,
                    "verification": h.record.verification,
                    "sources": [e.source_provider for e in h.record.evidence],
                    "files": [p for e in h.record.evidence for p in e.file_paths],
                    "matches": list(h.match_reasons),
                }
                for h in hits.items
            ],
        }

    def correct(self, record_id: str, revision: int, text: str):
        prior = self.store.inspect(record_id, allowed_scopes=self.scopes)
        if prior and prior["record"]["status"] == "superseded":
            raise RevisionConflictError("That revision was already superseded")
        if not prior or prior["record"]["status"] != "accepted":
            raise ValueError("Only an accepted record can be corrected")
        evidence = []
        for item in prior["record"]["evidence"]:
            old = EvidenceRef.from_dict(item)
            snap = self.snapshot(old.file_paths)
            if any(not oid for oid in snap.file_blobs.values()):
                raise ValueError("Missing anchor. Forget the obsolete record and save a new one.")
            evidence.append(
                EvidenceRef(
                    file_paths=old.file_paths,
                    symbols=old.symbols,
                    file_blobs=dict(snap.file_blobs),
                    commit_sha=snap.commit_sha,
                    branch=snap.branch,
                    source_provider="user",
                )
            )
        result = self.store.correct(
            record_id,
            allowed_scopes=self.scopes,
            expected_revision=revision,
            new_text=text,
            evidence=tuple(evidence),
        )

        from .vectors import purge

        purge(self)
        return result

    def forget(self, record_id: str, revision: int):
        result = self.store.forget(
            record_id, allowed_scopes=self.scopes, expected_revision=revision
        )
        if result.forgotten:
            from .vectors import purge

            purge(self)
        return result
