"""A scoped, local Git checkout with an explicit agent identity."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Iterable

from .core import (
    EvidenceRef,
    RecallHit,
    RecallResult,
    RepoSnapshot,
    RevisionConflictError,
    SpecMemStore,
    is_exact_polarity_inversion,
)
from .freshness import (
    evidence_still_equivalent,
    extract_candidate_anchors,
    git_blob_sha1,
    is_direct_contradiction,
    module_ast_hashes,
    symbol_body_hashes,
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
        self,
        repo: str | Path,
        agent: str,
        *,
        home: str | Path | None = None,
        vectors=None,
        task_id: str = "",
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
        self._instance_task_id = task_id.strip() or f"inst:{uuid.uuid4().hex[:12]}"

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
        scope: str = "agent",
    ) -> list[dict]:
        """Detect active accepted memories in the same scope/owner that directly contradict ``text``."""
        wanted_files = [str(f) for f in files if str(f).strip()]
        wanted_syms = [str(s) for s in symbols if str(s).strip()]
        target_scopes = ((scope, self.agent),)
        conflicts: list[dict] = []
        now = time.time()
        for entry in self.store.list_records(allowed_scopes=target_scopes, limit=200):
            row = entry.get("record", entry)
            if row.get("status") != "accepted" or row.get("scope") != scope:
                continue
            if row.get("owner_id") != self.agent:
                continue
            meta = row.get("metadata") or {}
            exp = meta.get("expires_at")
            if isinstance(exp, (int, float)) and exp <= now:
                continue
            if scope == "task" and meta.get("task_key") != self._instance_task_id:
                continue
            row_text = str(row.get("text") or "")
            if row_text.strip().casefold() == text.strip().casefold():
                continue
            row_files = [p for e in (row.get("evidence") or []) for p in (e.get("file_paths") or ())]
            row_syms = [s for e in (row.get("evidence") or []) for s in (e.get("symbols") or ())]
            if is_exact_polarity_inversion(
                text,
                row_text,
                files_a=wanted_files,
                files_b=row_files,
                symbols_a=wanted_syms,
                symbols_b=row_syms,
            ):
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
        extra_metadata: dict | None = None,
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

        ast_hashes = module_ast_hashes(self.root, eff_files) if eff_files else {}

        metadata: dict = dict(extra_metadata) if extra_metadata else {}
        if ast_hashes:
            metadata["module_ast_hashes"] = ast_hashes
        if scope == "task":
            ttl = DEFAULT_TASK_TTL_SECONDS if ttl_seconds is None else max(1, int(ttl_seconds))
            task_key = session.strip() or self._instance_task_id
            metadata["task_scoped"] = True
            metadata["task_key"] = task_key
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
            agent_scope = (("agent", self.agent),)
            target_ids: list[str] = []
            if supersedes:
                prior = self.store.inspect(supersedes, allowed_scopes=agent_scope)
                if not prior or prior["record"]["scope"] != "agent":
                    raise ValueError("Explicit predecessor must be an accepted agent-scope memory")
                target_ids.append(supersedes)
            elif supersede_conflicts:
                for c in self.find_conflicts(
                    text, files=eff_files, symbols=eff_symbols, kind=kind, scope="agent"
                ):
                    target_ids.append(str(c["id"]))
            if target_ids:
                primary_id = target_ids[0]
                prior = self.store.inspect(primary_id, allowed_scopes=agent_scope)
                if prior and prior["record"]["status"] == "accepted" and prior["record"]["scope"] == "agent":
                    res = self.store.correct(
                        primary_id,
                        allowed_scopes=agent_scope,
                        expected_revision=int(prior["record"]["revision"]),
                        new_text=text,
                        evidence=(evidence,),
                        metadata=metadata,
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
        now = time.time()
        fetch_limit = max(limit * 4, 25) if limit > 0 else 0
        fetch_tokens = max(max_tokens * 4, 2400) if max_tokens > 0 else 0
        raw_result = self.store.recall(
            query,
            allowed_scopes=self.scopes,
            symbols=symbols,
            paths=effective_paths,
            limit=fetch_limit,
            max_tokens=fetch_tokens,
            snapshot_resolver=self.snapshot,
            semantic_ids=ids,
            semantic_generation=generation,
            active_task_id=self._instance_task_id,
            now_ts=now,
        )
        # Filter expired or foreign/legacy-unidentified task records & rescue comment-only edits.

        def _is_hidden_task(rec) -> bool:
            meta = rec.metadata or {}
            exp = meta.get("expires_at")
            if isinstance(exp, (int, float)) and exp <= now:
                return True
            if rec.scope == "task":
                task_key = meta.get("task_key")
                if not task_key or task_key != self._instance_task_id:
                    return True
            return False

        candidates: list[RecallHit] = []
        for hit in raw_result.items:
            if _is_hidden_task(hit.record):
                continue
            candidates.append(hit)

        still_stale: list[RecallHit] = []
        for hit in raw_result.stale:
            if _is_hidden_task(hit.record):
                continue
            ast_hashes = (hit.record.metadata or {}).get("module_ast_hashes")
            if isinstance(ast_hashes, dict) and evidence_still_equivalent(
                self.root, hit.record.evidence, ast_hashes
            ):
                candidates.append(
                    RecallHit(
                        record=hit.record,
                        score=hit.score,
                        applicability="current",
                        applicability_reason="module_ast_unchanged",
                        match_reasons=hit.match_reasons,
                    )
                )
            else:
                still_stale.append(hit)

        candidates.sort(key=lambda h: (h.record.pinned, h.score), reverse=True)
        selected: list[RecallHit] = []
        used_tokens = 0
        for hit in candidates:
            if len(selected) >= limit:
                break
            est = max(1, len(hit.record.text) // 4 + 12)
            if max_tokens > 0 and used_tokens + est > max_tokens:
                continue
            selected.append(hit)
            used_tokens += est

        return RecallResult(
            items=tuple(selected),
            stale=tuple(still_stale),
            generation=raw_result.generation,
            estimated_tokens=used_tokens,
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
        all_paths: list[str] = []
        for item in prior["record"]["evidence"]:
            old = EvidenceRef.from_dict(item)
            snap = self.snapshot(old.file_paths)
            if any(not oid for oid in snap.file_blobs.values()):
                raise ValueError("Missing anchor. Forget the obsolete record and save a new one.")
            all_paths.extend(old.file_paths)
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
        fresh_meta = dict(prior["record"].get("metadata") or {})
        fresh_meta.pop("symbol_hashes", None)
        fresh_ast = module_ast_hashes(self.root, all_paths) if all_paths else {}
        if fresh_ast:
            fresh_meta["module_ast_hashes"] = fresh_ast
        else:
            fresh_meta.pop("module_ast_hashes", None)
        result = self.store.correct(
            record_id,
            allowed_scopes=self.scopes,
            expected_revision=revision,
            new_text=text,
            evidence=tuple(evidence),
            metadata=fresh_meta,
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
