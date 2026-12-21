"""Uniform competitor & SpecMem ablation adapter contract for B0.1–B5 benchmarks.

Design guarantees:
- Never adds the local checkout to sys.path; SpecMem adapters always bind to the
  installed `specmem` package (verified as published `1.0.0b2` in B0).
- Materializes a sanitized per-trial checkout when excluded files exist so hidden
  tests/answers never enter SpecMem guidance, graph caches, or competitor indexes.
- Keeps `static_guidance` (real repo AGENTS.md / CLAUDE.md) strictly separate from
  `append_only_notes` and `native_cli_memory`.
- Preserves each tool's documented default budget in `budget_mode="default"` (600
  tokens for SpecMem) and caps all arms equally in `budget_mode="equal_600"`.
- Materializes file/symbol iterables once so generators are never exhausted by
  validation.
- Fails closed on unconfigured vector models and unwired external drivers.
- Only cleans run-owned state directories (never arbitrary user directories).
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .manifest import is_excluded_path, materialize_sanitized_checkout, sync_sanitized_checkout

_OWNED_MARKER = ".specmem_bench_owned"


@dataclass
class RecallOutput:
    items: list[dict[str, Any]]
    estimated_tokens: int
    latency_ms: float
    stale_withheld: int = 0
    raw_metadata: dict[str, Any] | None = None


class MemoryAdapter:
    """Base contract implemented by every competitor and SpecMem ablation."""

    name: str = "base"
    tier: int = 1
    default_max_tokens: int | None = None

    def __init__(
        self,
        repo_root: Path,
        state_dir: Path,
        *,
        budget_mode: str = "equal_600",
        agent_id: str = "bench-agent",
        task_id: str = "task-0",
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.state_dir = Path(state_dir).resolve()
        self.budget_mode = budget_mode
        self.agent_id = agent_id
        self.task_id = task_id
        self.max_tokens: int | None = 600 if budget_mode == "equal_600" else self.default_max_tokens

    def preflight(self) -> tuple[bool, str]:
        """Return (available, reason). Never silently substitute another backend."""
        return False, "Not implemented"

    def _ensure_owned_state_dir(self) -> None:
        if self.state_dir.is_symlink():
            raise ValueError(f"Refusing symlinked state directory: {self.state_dir}")
        if self.state_dir.exists():
            if not (self.state_dir / _OWNED_MARKER).exists() and any(self.state_dir.iterdir()):
                raise FileExistsError(
                    f"Refusing to claim preexisting non-empty directory: {self.state_dir}"
                )
        else:
            self.state_dir.mkdir(parents=True, exist_ok=True)
        marker = self.state_dir / _OWNED_MARKER
        if not marker.exists():
            marker.write_text("bench\n", encoding="utf-8")

    def reset(self) -> None:
        """Reset per-task state cleanly between trials (refuses unowned directories)."""
        if self.state_dir.exists():
            if not (self.state_dir / _OWNED_MARKER).exists() and any(self.state_dir.iterdir()):
                raise ValueError(
                    f"Refusing to recursively delete unowned state directory: {self.state_dir}"
                )
            shutil.rmtree(self.state_dir, ignore_errors=True)
        self._ensure_owned_state_dir()

    def _validate_and_materialize_anchors(
        self, files: Iterable[str], symbols: Iterable[str]
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        eff_files = tuple(str(p) for p in files if str(p).strip())
        eff_symbols = tuple(str(s) for s in symbols if str(s).strip())
        for p in eff_files:
            if is_excluded_path(p):
                raise ValueError(f"Anti-leakage violation: attempted to anchor excluded path {p!r}")
        return eff_files, eff_symbols

    def ingest(
        self,
        text: str,
        *,
        files: Iterable[str] = (),
        symbols: Iterable[str] = (),
        scope: str = "agent",
        source_id: str = "",
        ttl_seconds: int | None = None,
    ) -> str | None:
        """Ingest one memory item, rejecting forbidden hidden-test/answer anchors."""
        self._validate_and_materialize_anchors(files, symbols)
        return None

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        raise NotImplementedError

    def forget(self, record_id: str, revision: int = 1) -> bool:
        return False

    def disk_bytes(self) -> int:
        if not self.state_dir.exists():
            return 0
        return sum(p.stat().st_size for p in self.state_dir.rglob("*") if p.is_file())

    def close(self) -> None:
        pass


class MemoryOffAdapter(MemoryAdapter):
    """Mandatory control: zero cross-session memory."""

    name = "memory_off"
    tier = 1
    default_max_tokens = 0

    def preflight(self) -> tuple[bool, str]:
        return True, "Built-in zero-memory control"

    def ingest(self, text: str, **kwargs) -> str | None:
        super().ingest(text, **kwargs)
        return None

    def recall(self, query: str, *, paths=(), symbols=(), limit: int = 5) -> RecallOutput:
        t0 = time.perf_counter()
        return RecallOutput(items=[], estimated_tokens=0, latency_ms=(time.perf_counter() - t0) * 1000.0)


class StaticGuidanceAdapter(MemoryAdapter):
    """Static repository AGENTS.md / CLAUDE.md baseline (native CLI memory strictly off)."""

    name = "static_guidance"
    tier = 1
    default_max_tokens = None

    def preflight(self) -> tuple[bool, str]:
        return True, "Reads actual repository AGENTS.md / CLAUDE.md (native CLI memory off)"

    def ingest(self, text: str, *, files=(), symbols=(), scope="agent", source_id="", ttl_seconds=None) -> str | None:
        self._validate_and_materialize_anchors(files, symbols)
        # Static guidance does not dynamically mutate repository instruction files.
        return None

    def recall(self, query: str, *, paths=(), symbols=(), limit: int = 5) -> RecallOutput:
        t0 = time.perf_counter()
        chunks: list[dict[str, Any]] = []
        used_chars = 0
        char_cap = (self.max_tokens * 4) if self.max_tokens is not None else 64000
        for rel in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            if is_excluded_path(rel):
                continue
            p = self.repo_root / rel
            if not p.is_file() or p.is_symlink():
                continue
            body = p.read_text(encoding="utf-8", errors="replace").strip()
            if not body:
                continue
            remaining = max(0, char_cap - used_chars)
            if remaining <= 0:
                break
            piece = body[:remaining]
            chunks.append({"id": rel, "text": piece})
            used_chars += len(piece)
        est_tokens = max(1, used_chars // 4) if used_chars else 0
        return RecallOutput(
            items=chunks,
            estimated_tokens=est_tokens,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )


class AppendOnlyNotesAdapter(MemoryAdapter):
    """Unanchored append-only Markdown notes baseline (no Git freshness or TTL)."""

    name = "append_only_notes"
    tier = 1
    default_max_tokens = None

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._notes_file = self.state_dir / "NOTES.md"

    def preflight(self) -> tuple[bool, str]:
        return True, "Local unanchored append-only Markdown notes baseline"

    def ingest(self, text: str, *, files=(), symbols=(), scope="agent", source_id="", ttl_seconds=None) -> str | None:
        self._validate_and_materialize_anchors(files, symbols)
        self._ensure_owned_state_dir()
        existing = self._notes_file.read_text(encoding="utf-8") if self._notes_file.exists() else ""
        self._notes_file.write_text(existing + f"- {text}\n", encoding="utf-8")
        return source_id or f"note:{len(existing)}"

    def recall(self, query: str, *, paths=(), symbols=(), limit: int = 5) -> RecallOutput:
        t0 = time.perf_counter()
        if not self._notes_file.exists():
            return RecallOutput(items=[], estimated_tokens=0, latency_ms=(time.perf_counter() - t0) * 1000.0)
        raw = self._notes_file.read_text(encoding="utf-8")
        char_cap = (self.max_tokens * 4) if self.max_tokens is not None else len(raw)
        trimmed = raw[:char_cap]
        est_tokens = max(1, len(trimmed) // 4) if trimmed else 0
        return RecallOutput(
            items=[{"id": "NOTES.md", "text": trimmed}] if trimmed else [],
            estimated_tokens=est_tokens,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )


class LocalTranscriptFTSAdapter(MemoryAdapter):
    """Real local zero-LLM SQLite FTS5 BM25 transcript retriever ("Bitter Lesson" / deja-vu peer).

    Indexes verbatim ingested transcripts into a persistent SQLite FTS5 table on disk
    (survives restarts, supports Forget, enforces exact token budgets, zero Git freshness).
    """

    name = "raw_fts_transcripts"
    tier = 1
    default_max_tokens = 1200

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._conn: sqlite3.Connection | None = None

    def preflight(self) -> tuple[bool, str]:
        return True, "Local persistent SQLite FTS5 BM25 transcript retriever (zero LLM, zero freshness)"

    def _ensure_open(self) -> sqlite3.Connection:
        if self._conn is None:
            self._ensure_owned_state_dir()
            db_path = self.state_dir / "transcripts.sqlite3"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transcripts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS transcripts_fts
                USING fts5(text, content='transcripts', content_rowid='id')
                """
            )
            conn.commit()
            self._conn = conn
        return self._conn

    def reset(self) -> None:
        self.close()
        super().reset()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def ingest(
        self,
        text: str,
        *,
        files: Iterable[str] = (),
        symbols: Iterable[str] = (),
        scope: str = "agent",
        source_id: str = "",
        ttl_seconds: int | None = None,
    ) -> str | None:
        self._validate_and_materialize_anchors(files, symbols)
        conn = self._ensure_open()
        cur = conn.execute("INSERT INTO transcripts(text) VALUES (?)", (text,))
        rowid = int(cur.lastrowid)
        conn.execute("INSERT INTO transcripts_fts(rowid, text) VALUES (?, ?)", (rowid, text))
        conn.commit()
        return str(rowid)

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        conn = self._ensure_open()
        t0 = time.perf_counter()
        terms = list(dict.fromkeys(re.findall(r"[A-Za-z0-9_]+", (query or "")[:1000])))[:10]
        if not terms:
            return RecallOutput(items=[], estimated_tokens=0, latency_ms=(time.perf_counter() - t0) * 1000.0)
        fts = " OR ".join(f'"{t}"' for t in terms)
        rows = conn.execute(
            """
            SELECT t.id, t.text
            FROM transcripts_fts f
            JOIN transcripts t ON t.id = f.rowid
            WHERE transcripts_fts MATCH ?
            ORDER BY bm25(transcripts_fts)
            LIMIT ?
            """,
            (fts, max(1, int(limit))),
        ).fetchall()
        budget = 1200 if self.max_tokens is None else self.max_tokens
        items: list[dict[str, Any]] = []
        used_tokens = 0
        lowered_terms = [t.lower() for t in terms]
        for rid, text in rows:
            rem_tokens = budget - used_tokens
            if rem_tokens < 8:
                break
            max_chars = max(0, (rem_tokens - 4) * 4)
            excerpt = text
            if len(excerpt) > max_chars:
                # Center excerpt window on the first matching query term so long transcripts
                # (>2,384 chars) are windowed rather than silently dropped.
                low = excerpt.lower()
                pos = -1
                for term in lowered_terms:
                    idx = low.find(term)
                    if idx != -1:
                        pos = idx
                        break
                start = max(0, pos - max_chars // 3) if pos != -1 else 0
                excerpt = excerpt[start : start + max_chars]
            est = max(1, (len(excerpt) + 3) // 4 + 4)
            if used_tokens + est > budget:
                continue
            items.append({"id": str(rid), "text": excerpt})
            used_tokens += est
        return RecallOutput(
            items=items,
            estimated_tokens=used_tokens,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def forget(self, record_id: str, revision: int = 1) -> bool:
        conn = self._ensure_open()
        row = conn.execute("SELECT id, text FROM transcripts WHERE id = ?", (int(record_id),)).fetchone()
        if row is None:
            return False
        conn.execute(
            "INSERT INTO transcripts_fts(transcripts_fts, rowid, text) VALUES ('delete', ?, ?)",
            (row[0], row[1]),
        )
        conn.execute("DELETE FROM transcripts WHERE id = ?", (row[0],))
        conn.commit()
        return True


def _repo_has_excluded_files(root: Path) -> bool:
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for d in dirnames:
            if is_excluded_path((rel_dir / d).as_posix()):
                return True
        for f in filenames:
            if is_excluded_path((rel_dir / f).as_posix()):
                return True
    return False


class SpecMemAblationAdapter(MemoryAdapter):
    """SpecMem 1.0.0b2 ablation adapter using the installed isolated wheel."""

    tier = 1
    default_max_tokens = 600

    def __init__(
        self,
        repo_root: Path,
        state_dir: Path,
        *,
        mode: str = "specmem_full",
        budget_mode: str = "equal_600",
        agent_id: str = "bench-agent",
        task_id: str = "task-0",
        vectors=None,
    ) -> None:
        super().__init__(
            repo_root,
            state_dir,
            budget_mode=budget_mode,
            agent_id=agent_id,
            task_id=task_id,
        )
        self.mode = mode
        self.name = mode
        self._vectors = vectors
        self._mem = None
        self._effective_repo: Path | None = None
        self._sanitized_tmp_parent: Path | None = None

    def preflight(self) -> tuple[bool, str]:
        try:
            import specmem

            ver = getattr(specmem, "__version__", "unknown")
            if self.mode == "specmem_vectors" and self._vectors is None:
                return False, "No embedding model or index configured for specmem_vectors ablation"
            return True, f"Installed specmem=={ver} ({specmem.__file__})"
        except ImportError as exc:
            return False, f"specmem wheel not installed: {exc}"

    def _ensure_open(self):
        if self._mem is None:
            from specmem import RepositoryMemory

            self._ensure_owned_state_dir()
            # If the source repo contains excluded oracle/test files, materialize a sanitized
            # checkout in a fresh temp directory OUTSIDE state_dir (so checkout files never
            # inflate memory disk_bytes) and mirror live edits before every ingest/recall.
            if _repo_has_excluded_files(self.repo_root):
                tmp_parent = Path(tempfile.mkdtemp(prefix="specmem-sanitized-"))
                self._sanitized_tmp_parent = tmp_parent
                self._effective_repo = materialize_sanitized_checkout(
                    self.repo_root, tmp_parent / "repo"
                )
            else:
                self._effective_repo = self.repo_root

            self._mem = RepositoryMemory(
                self._effective_repo,
                self.agent_id,
                home=self.state_dir,
                vectors=self._vectors if self.mode in ("specmem_vectors", "specmem_full") else None,
                task_id=self.task_id,
            )
        elif self._sanitized_tmp_parent is not None and self._effective_repo is not None:
            sync_sanitized_checkout(self.repo_root, self._effective_repo)
        return self._mem

    def reset(self) -> None:
        self.close()
        super().reset()

    def close(self) -> None:
        if self._mem is not None:
            self._mem.store.close()
            self._mem = None
        if self._sanitized_tmp_parent is not None:
            shutil.rmtree(self._sanitized_tmp_parent, ignore_errors=True)
            self._sanitized_tmp_parent = None
        self._effective_repo = None

    def ingest(
        self,
        text: str,
        *,
        files: Iterable[str] = (),
        symbols: Iterable[str] = (),
        scope: str = "agent",
        source_id: str = "",
        ttl_seconds: int | None = None,
    ) -> str | None:
        eff_files, eff_symbols = self._validate_and_materialize_anchors(files, symbols)
        mem = self._ensure_open()
        # Unanchored ablation intentionally omits file anchors to isolate freshness value.
        anchored_files = () if self.mode == "specmem_lexical" else eff_files
        rec = mem.remember(
            text,
            files=anchored_files,
            symbols=eff_symbols,
            scope=scope,
            source=source_id,
            ttl_seconds=ttl_seconds,
        )
        return rec.id if rec is not None else None

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        mem = self._ensure_open()
        eff_paths = tuple(str(p) for p in paths if str(p).strip() and not is_excluded_path(str(p)))
        eff_syms = tuple(str(s) for s in symbols if str(s).strip())
        budget = 600 if self.max_tokens is None else self.max_tokens
        t0 = time.perf_counter()
        expand_graph = self.mode in ("specmem_graph", "specmem_full")
        res = mem.recall(
            query,
            paths=eff_paths,
            symbols=eff_syms,
            limit=limit,
            max_tokens=budget,
            expand_graph=expand_graph,
        )
        items = [{"id": h.record.id, "text": h.record.text, "score": h.score} for h in res.items]
        est_tokens = res.estimated_tokens
        if self.mode in ("specmem_guidance", "specmem_full") and query.strip():
            rem_tokens = max(0, budget - est_tokens)
            if rem_tokens >= 16:
                g = mem.search_guidance(query, limit=2, max_chars=rem_tokens * 4)
                for g_item in g.get("items", ()):
                    g_path = str(g_item.get("path") or "")
                    if is_excluded_path(g_path):
                        continue
                    rem_tokens = max(0, budget - est_tokens)
                    if rem_tokens < 4:
                        break
                    snippet = str(g_item.get("snippet") or "")
                    max_snippet_chars = max(0, (rem_tokens - 1) * 4)
                    if len(snippet) > max_snippet_chars:
                        snippet = snippet[:max_snippet_chars]
                    if not snippet:
                        continue
                    add_tokens = max(1, (len(snippet) + 3) // 4)
                    if est_tokens + add_tokens > budget:
                        continue
                    items.append({"id": f"guidance:{g_path}", "text": snippet})
                    est_tokens += add_tokens
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return RecallOutput(
            items=items,
            estimated_tokens=est_tokens,
            latency_ms=elapsed_ms,
            stale_withheld=len(res.stale),
        )

    def forget(self, record_id: str, revision: int = 1) -> bool:
        mem = self._ensure_open()
        return bool(mem.forget(record_id, revision).forgotten)


class ExternalCompetitorAdapter(MemoryAdapter):
    """Fail-closed adapter shell for external Tier 1 / Tier 2 competitors.

    Separates `installed` from `wired_and_functional`: never reports `preflight() == True`
    until a real execution driver is implemented and verified end-to-end.
    """

    def __init__(
        self,
        comp_id: str,
        repo_root: Path,
        state_dir: Path,
        *,
        tier: int = 1,
        check_binary: str | None = None,
        check_module: str | None = None,
        check_env: str | None = None,
        install_hint: str = "",
        driver_wired: bool = False,
        **kwargs,
    ) -> None:
        super().__init__(repo_root, state_dir, **kwargs)
        self.name = comp_id
        self.tier = tier
        self._check_binary = check_binary
        self._check_module = check_module
        self._check_env = check_env
        self._install_hint = install_hint
        self._driver_wired = driver_wired

    def preflight(self) -> tuple[bool, str]:
        missing: list[str] = []
        if self._check_binary and shutil.which(self._check_binary) is None:
            missing.append(f"binary `{self._check_binary}` not on PATH")
        if self._check_module and importlib.util.find_spec(self._check_module) is None:
            missing.append(f"Python package `{self._check_module}` not installed")
        if self._check_env and not os.environ.get(self._check_env):
            missing.append(f"env var `{self._check_env}` not set")
        if missing:
            hint = f" ({self._install_hint})" if self._install_hint else ""
            return False, "not_installed: " + "; ".join(missing) + hint
        if not self._driver_wired:
            return (
                False,
                f"installed_not_wired: `{self.name}` prerequisite found, but live execution driver is not yet wired",
            )
        return True, "Ready"

    def recall(self, query: str, *, paths=(), symbols=(), limit: int = 5) -> RecallOutput:
        ok, reason = self.preflight()
        if not ok:
            raise RuntimeError(f"Adapter `{self.name}` unavailable: {reason}")
        raise NotImplementedError(f"Driver for `{self.name}` not implemented")


def build_adapter(
    arm_id: str,
    repo_root: Path,
    state_dir: Path,
    *,
    budget_mode: str = "equal_600",
    agent_id: str = "bench-agent",
    task_id: str = "task-0",
    vectors=None,
) -> MemoryAdapter:
    """Instantiate any Tier 1, Tier 2, or SpecMem ablation adapter by manifest ID."""
    common = dict(budget_mode=budget_mode, agent_id=agent_id, task_id=task_id)
    if arm_id == "memory_off":
        return MemoryOffAdapter(repo_root, state_dir, **common)
    if arm_id == "static_guidance":
        return StaticGuidanceAdapter(repo_root, state_dir, **common)
    if arm_id == "append_only_notes":
        return AppendOnlyNotesAdapter(repo_root, state_dir, **common)
    if arm_id == "raw_fts_transcripts":
        return LocalTranscriptFTSAdapter(repo_root, state_dir, **common)
    if arm_id == "membrick":
        from .real_competitors import MembrickAdapter

        return MembrickAdapter(repo_root, state_dir, **common)
    if arm_id == "deja_vu":
        from .real_competitors import DejaVuAdapter

        return DejaVuAdapter(repo_root, state_dir, **common)
    if arm_id == "mem0":
        from .real_competitors import Mem0LocalAdapter

        return Mem0LocalAdapter(repo_root, state_dir, **common)
    if arm_id == "supermemory":
        from .real_competitors import SupermemoryAdapter

        return SupermemoryAdapter(repo_root, state_dir, **common)
    if arm_id == "claude_mem":
        from .real_competitors import ClaudeMemAdapter

        return ClaudeMemAdapter(repo_root, state_dir, **common)
    if arm_id == "hindsight":
        from .real_competitors import HindsightAdapter

        return HindsightAdapter(repo_root, state_dir, **common)
    if arm_id == "clickhouse_loom":
        from .real_competitors import ClickHouseLoomAdapter

        return ClickHouseLoomAdapter(repo_root, state_dir, **common)
    if arm_id in (
        "specmem_lexical",
        "specmem_fresh",
        "specmem_graph",
        "specmem_guidance",
        "specmem_vectors",
        "specmem_full",
    ):
        return SpecMemAblationAdapter(repo_root, state_dir, mode=arm_id, vectors=vectors, **common)

    external_specs: dict[str, dict[str, Any]] = {
        "native_cli_memory": dict(
            tier=1,
            check_binary="claude",
            install_hint="Pre-authenticated native CLI required; static AGENTS.md kept separate",
        ),
        "claude_mem": dict(
            tier=1,
            check_binary="claude-mem",
            install_hint="Install claude-mem locally for Tier 1 comparison",
        ),
        "hindsight": dict(
            tier=1,
            check_module="hindsight",
            install_hint="uv pip install hindsight",
        ),
        "clickhouse_loom": dict(
            tier=1,
            check_binary="docker",
            install_hint="Local ClickHouse Loom Docker stack required",
        ),
        "mem0": dict(
            tier=1,
            check_module="mem0",
            install_hint="uv pip install mem0ai",
        ),
        "membrick": dict(
            tier=1,
            check_binary="membrick",
            install_hint="Install Membrick CLI locally",
        ),
        "deja_vu": dict(
            tier=1,
            check_binary="deja-vu",
            install_hint="Install deja-vu CLI locally",
        ),
        "letta": dict(
            tier=1,
            check_module="letta",
            install_hint="uv pip install letta",
        ),
        "supermemory": dict(
            tier=2,
            check_env="SUPERMEMORY_API_KEY",
            install_hint="Set SUPERMEMORY_API_KEY for Tier 2 conditional run",
        ),
    }
    if arm_id in external_specs:
        return ExternalCompetitorAdapter(arm_id, repo_root, state_dir, **external_specs[arm_id], **common)
    raise ValueError(f"Unknown benchmark arm: {arm_id!r}")
