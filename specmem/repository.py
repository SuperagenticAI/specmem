"""A scoped, local Git checkout with an explicit agent identity."""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Iterable

from .core import EvidenceRef, RepoSnapshot, RevisionConflictError, SpecMemStore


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
        self.store = SpecMemStore(state / (self.repo_id + ".sqlite3"), repo_id=self.repo_id)
        self.vectors = vectors
        self.scopes = (("agent", self.agent),)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.store.close()

    def snapshot(self, paths: Iterable[str] = ()) -> RepoSnapshot:
        blobs = {}
        for name in dict.fromkeys(paths):
            rel = Path(name)
            if not name or rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts:
                raise ValueError("Use repository-relative working files")
            file = self.root / rel
            if file.resolve() != file or not file.resolve().is_relative_to(self.root):
                raise ValueError("Symlink anchors are unsupported")
            blobs[name] = (
                git(self.root, "hash-object", "--no-filters", "--", str(file)) or None
                if file.is_file()
                else None
            )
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
    ):
        if kind not in {
            "decision",
            "procedure",
            "requirement",
            "observation",
            "checkpoint",
        }:
            raise ValueError("Use an ordinary coding memory kind. Checks require host evidence.")
        snapshot = self.snapshot(files) if files else RepoSnapshot(repo_id=self.repo_id)
        if any(not value for value in snapshot.file_blobs.values()):
            raise ValueError("A file anchor could not be read")
        evidence = EvidenceRef(
            file_paths=tuple(snapshot.file_blobs),
            symbols=tuple(symbols),
            file_blobs=dict(snapshot.file_blobs),
            commit_sha=snapshot.commit_sha,
            branch=snapshot.branch,
            job_id=session,
            source_provider=provider,
        )
        return self.store.remember(
            text,
            scope="agent",
            owner_id=self.agent,
            kind=kind,
            status="proposed" if propose else "accepted",
            verification="unverified" if propose else "user_confirmed",
            evidence=(evidence,),
            source_key=source,
            pinned=pinned,
        )

    def search_code(self, query, **kwargs):
        from .code import search_code

        return search_code(self.root, query, **kwargs)

    def search_guidance(self, query, **kwargs):
        from .guidance import search_guidance

        return search_guidance(self.root, query, **kwargs)

    def related_files(self, *, paths=(), symbols=(), depth=1, limit=10):
        from .graph import related_files

        return related_files(self.root, paths=paths, symbols=symbols, depth=depth, limit=limit)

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
        return self.store.recall(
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
