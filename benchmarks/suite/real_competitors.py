"""Real, live local competitor adapters for head-to-head benchmarking against SpecMem 1.0.0b2.

Implements real third-party memory tools (zero fakes, zero stubs):
1. `MembrickAdapter` — real `membrick` (RooAGI/Membrick, Rust-backed Python package)
2. `DejaVuAdapter` — real `@vshulcz/deja-vu` (Go CLI, isolated per-trial HOME)
3. `Mem0LocalAdapter` — real `mem0ai` (local Qdrant + local sentence-transformers embeddings)
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Iterable

from .adapters import MemoryAdapter, RecallOutput


class MembrickAdapter(MemoryAdapter):
    """Real RooAGI/Membrick Rust-backed local memory adapter."""

    name = "membrick"
    tier = 1
    default_max_tokens = 1200

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._mem = None
        self._user_id = f"{self.agent_id}:{hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:12]}"

    def preflight(self) -> tuple[bool, str]:
        try:
            import membrick

            return True, f"Installed membrick ({membrick.__file__})"
        except ImportError as exc:
            return False, f"membrick not installed: {exc}"

    def _ensure_open(self):
        if self._mem is None:
            import membrick

            self._ensure_owned_state_dir()
            mb_dir = self.state_dir / "mb_store"
            if (mb_dir / "membrick.toml").exists() or mb_dir.exists():
                self._mem = membrick.Memory(path=str(mb_dir))
            else:
                mb_dir.mkdir(parents=True, exist_ok=True)
                self._mem = membrick.Memory.init(str(mb_dir))
        return self._mem

    def reset(self) -> None:
        self.close()
        super().reset()

    def close(self) -> None:
        if self._mem is not None:
            try:
                self._mem.close()
            except Exception:
                pass
            self._mem = None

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
        m = self._ensure_open()
        res = m.add(
            [{"role": "user", "content": text}],
            user_id=self._user_id,
            session_id=self.task_id,
            wait_for_visibility=True,
        )
        doc_ids = ((res or {}).get("adjudication") or {}).get("doc_ids") or []
        return str(doc_ids[0]) if doc_ids else str((res or {}).get("request_id") or "")

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        m = self._ensure_open()
        t0 = time.perf_counter()
        res = m.search(query, user_id=self._user_id, top_k=max(1, int(limit)))
        budget = 1200 if self.max_tokens is None else self.max_tokens
        items: list[dict[str, Any]] = []
        used = 0
        for row in (res or {}).get("data") or ():
            content = str(row.get("content") or "")
            rem = budget - used
            if rem < 8:
                break
            max_chars = max(0, (rem - 4) * 4)
            excerpt = content[:max_chars] if len(content) > max_chars else content
            est = max(1, (len(excerpt) + 3) // 4 + 4)
            if used + est > budget:
                continue
            items.append({"id": str(row.get("id") or "mb"), "text": excerpt, "score": row.get("score", 0.0)})
            used += est
        return RecallOutput(
            items=items,
            estimated_tokens=used,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def forget(self, record_id: str, revision: int = 1) -> bool:
        m = self._ensure_open()
        try:
            m.delete(record_id, user_id=self._user_id)
            return True
        except Exception:
            return False


class DejaVuAdapter(MemoryAdapter):
    """Real `@vshulcz/deja-vu` Go CLI adapter with isolated per-trial HOME."""

    name = "deja_vu"
    tier = 1
    default_max_tokens = 1000

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._project = f"proj_{hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]}"
        self._bin = self._resolve_deja_bin()

    @staticmethod
    def _resolve_deja_bin() -> list[str]:
        direct = shutil.which("deja")
        if direct:
            return [direct]
        return ["npx", "-y", "@vshulcz/deja-vu"]

    def preflight(self) -> tuple[bool, str]:
        if shutil.which("deja") or shutil.which("npx"):
            return True, f"Using {' '.join(self._bin)}"
        return False, "Neither `deja` nor `npx` found on PATH"

    def _env(self) -> dict[str, str]:
        self._ensure_owned_state_dir()
        home_dir = self.state_dir / "deja_home"
        home_dir.mkdir(parents=True, exist_ok=True)
        return {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(home_dir),
            "TMPDIR": str(self.state_dir),
            "NO_COLOR": "1",
        }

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
        cleaned = " ".join(str(text).split())[:1500]
        subprocess.run(
            [*self._bin, "remember", cleaned, "--project", self._project],
            env=self._env(),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return source_id or f"deja:{hashlib.sha256(cleaned.encode()).hexdigest()[:12]}"

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        t0 = time.perf_counter()
        # Extract concise search terms (deja CLI expects clean query words)
        words = list(dict.fromkeys(re.findall(r"[A-Za-z0-9_]{3,}", query or "")))[:8]
        q = " ".join(words)
        if not q:
            return RecallOutput(items=[], estimated_tokens=0, latency_ms=(time.perf_counter() - t0) * 1000.0)
        proc = subprocess.run(
            [*self._bin, "recall", q, "--project", self._project, "--limit", str(max(1, int(limit)))],
            env=self._env(),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        ms = (time.perf_counter() - t0) * 1000.0
        raw = (proc.stdout or "").strip()
        # Extract lines inside <deja-recall>...</deja-recall> that represent actual matches
        m = re.search(r"<deja-recall>(.*?)</deja-recall>", raw, re.DOTALL)
        body = m.group(1).strip() if m else raw
        if not body or "(0 matches)" in body or "no matches" in body.lower():
            return RecallOutput(items=[], estimated_tokens=0, latency_ms=ms)
        # Strip deja's framing header so only recalled content is counted fairly
        content_lines = [
            ln for ln in body.splitlines()
            if ln.strip() and not ln.startswith(("Recalled history.", "deja recall for "))
        ]
        if not content_lines:
            return RecallOutput(items=[], estimated_tokens=0, latency_ms=ms)
        joined = "\n".join(content_lines)
        budget = 1000 if self.max_tokens is None else self.max_tokens
        max_chars = budget * 4
        trimmed = joined[:max_chars]
        est = max(1, (len(trimmed) + 3) // 4)
        return RecallOutput(
            items=[{"id": "deja:recall", "text": trimmed}],
            estimated_tokens=est,
            latency_ms=ms,
        )


class Mem0LocalAdapter(MemoryAdapter):
    """Real `mem0ai` local OSS adapter (local Qdrant + local sentence-transformers)."""

    name = "mem0"
    tier = 1
    default_max_tokens = 1200

    def __init__(self, *args, infer: bool = False, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._mem = None
        self._infer = infer
        self._user_id = f"{self.agent_id}:{hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:12]}"

    def preflight(self) -> tuple[bool, str]:
        try:
            import mem0
            import sentence_transformers  # noqa: F401

            return True, f"Installed mem0 ({mem0.__file__}) + local sentence-transformers"
        except ImportError as exc:
            return False, f"mem0 or sentence-transformers not installed: {exc}"

    def _ensure_open(self):
        if self._mem is None:
            from mem0 import Memory

            self._ensure_owned_state_dir()
            qdrant_dir = self.state_dir / "qdrant"
            qdrant_dir.mkdir(parents=True, exist_ok=True)
            cfg: dict[str, Any] = {
                "llm": {
                    "provider": "openai",
                    "config": {
                        "model": "local-unused-infer-false",
                        "api_key": "local-unused-infer-false",
                    },
                },
                "embedder": {
                    "provider": "huggingface",
                    "config": {
                        "model": "sentence-transformers/all-MiniLM-L6-v2",
                        "embedding_dims": 384,
                    },
                },
                "vector_store": {
                    "provider": "qdrant",
                    "config": {
                        "path": str(qdrant_dir),
                        "embedding_model_dims": 384,
                    },
                },
            }
            self._mem = Memory.from_config(cfg)
        return self._mem

    def reset(self) -> None:
        self.close()
        super().reset()

    def close(self) -> None:
        self._mem = None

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
        m = self._ensure_open()
        res = m.add(text, user_id=self._user_id, infer=self._infer)
        results = (res or {}).get("results") if isinstance(res, dict) else []
        if results and isinstance(results[0], dict):
            return str(results[0].get("id") or "")
        return source_id or None

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        m = self._ensure_open()
        t0 = time.perf_counter()
        res = m.search(query, filters={"user_id": self._user_id}, limit=max(1, int(limit)))
        ms = (time.perf_counter() - t0) * 1000.0
        rows = (res or {}).get("results") if isinstance(res, dict) else (res or [])
        budget = 1200 if self.max_tokens is None else self.max_tokens
        items: list[dict[str, Any]] = []
        used = 0
        for row in rows:
            content = str(row.get("memory") or row.get("text") or "")
            rem = budget - used
            if rem < 8:
                break
            max_chars = max(0, (rem - 4) * 4)
            excerpt = content[:max_chars] if len(content) > max_chars else content
            est = max(1, (len(excerpt) + 3) // 4 + 4)
            if used + est > budget:
                continue
            items.append({"id": str(row.get("id") or "mem0"), "text": excerpt, "score": row.get("score", 0.0)})
            used += est
        return RecallOutput(items=items, estimated_tokens=used, latency_ms=ms)

    def forget(self, record_id: str, revision: int = 1) -> bool:
        m = self._ensure_open()
        try:
            m.delete(record_id)
            return True
        except Exception:
            return False


class SupermemoryAdapter(MemoryAdapter):
    """Real Supermemory API adapter (`supermemory` Python SDK, isolated per-trial namespace)."""

    name = "supermemory"
    tier = 2
    default_max_tokens = 1200

    def __init__(self, *args, key_file: Path | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._key_file = key_file or Path("/tmp/supermemory.txt")
        self._client = None
        self._namespace = self._load_or_init_namespace("sm")
        self._dirty = False

    def _ns_marker_file(self) -> Path:
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        return self.state_dir / f".supermemory_ns_{repo_hash}"

    def _load_or_init_namespace(self, prefix: str) -> str:
        marker = self._ns_marker_file()
        if marker.is_file():
            saved = marker.read_text(encoding="utf-8").strip()
            if saved:
                return saved
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        state_hash = hashlib.sha256(str(self.state_dir).encode()).hexdigest()[:8]
        return f"{prefix}_{state_hash}_{repo_hash}"

    def _get_key(self) -> str:
        k = os.environ.get("SUPERMEMORY_API_KEY", "").strip()
        if not k and self._key_file.is_file():
            k = self._key_file.read_text(encoding="utf-8").strip()
        return k

    def preflight(self) -> tuple[bool, str]:
        try:
            import supermemory  # noqa: F401
        except ImportError as exc:
            return False, f"supermemory SDK not installed: {exc}"
        if not self._get_key():
            return False, "SUPERMEMORY_API_KEY not set and /tmp/supermemory.txt not found"
        return True, "Supermemory API ready"

    def _ensure_open(self):
        if self._client is None:
            from supermemory import Supermemory

            key = self._get_key()
            if not key:
                raise RuntimeError("Missing Supermemory API key")
            self._client = Supermemory(api_key=key)
        return self._client

    def reset(self) -> None:
        super().reset()
        # Use a fresh unique namespace per reset and persist it in state_dir so sibling
        # handles (e.g. task-B probes on the same repo/state_dir) open the exact same backend.
        self._ensure_owned_state_dir()
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        self._namespace = f"sm_{int(time.time() * 1000000) % 1000000000}_{repo_hash}"
        self._ns_marker_file().write_text(self._namespace, encoding="utf-8")
        self._dirty = False

    def close(self) -> None:
        self._client = None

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
        client = self._ensure_open()
        res = client.add(self._namespace, content=str(text)[:4000])
        self._dirty = True
        return str(getattr(res, "id", "") or source_id)

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        client = self._ensure_open()
        if self._dirty:
            # Give Supermemory's async ingestion pipeline a fair indexing window once per batch.
            time.sleep(8.0)
            self._dirty = False
        t0 = time.perf_counter()
        res = client.search(self._namespace, query=str(query)[:1500], limit=max(1, int(limit)))
        ms = (time.perf_counter() - t0) * 1000.0
        rows = getattr(res, "results", None) or []
        budget = 1200 if self.max_tokens is None else self.max_tokens
        items: list[dict[str, Any]] = []
        used = 0
        for row in rows:
            # Support both document chunks and extracted memory items
            content = ""
            if hasattr(row, "memory") and row.memory:
                content = str(row.memory)
            elif hasattr(row, "chunk") and row.chunk:
                content = str(row.chunk)
            elif hasattr(row, "chunks") and row.chunks:
                content = " ".join(str(getattr(c, "content", "") or "") for c in row.chunks)
            elif hasattr(row, "content") and row.content:
                content = str(row.content)
            elif isinstance(row, dict):
                content = str(row.get("memory") or row.get("chunk") or row.get("content") or "")
            content = content.strip()
            if not content:
                continue
            rem = budget - used
            if rem < 8:
                break
            max_chars = max(0, (rem - 4) * 4)
            excerpt = content[:max_chars] if len(content) > max_chars else content
            est = max(1, (len(excerpt) + 3) // 4 + 4)
            if used + est > budget:
                continue
            rid = str(getattr(row, "id", None) or getattr(row, "document_id", None) or "sm")
            items.append({"id": rid, "text": excerpt})
            used += est
        return RecallOutput(items=items, estimated_tokens=used, latency_ms=ms)

    def forget(self, record_id: str, revision: int = 1) -> bool:
        client = self._ensure_open()
        try:
            client.memories.forget(self._namespace, ids=[record_id])
            return True
        except Exception:
            return False


class ClaudeMemAdapter(MemoryAdapter):
    """Real `thedotmack/claude-mem` local HTTP worker adapter (progressive search -> batch fetch)."""

    name = "claude_mem"
    tier = 1
    default_max_tokens = 1200

    def __init__(self, *args, base_url: str | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._base_url = (base_url or os.environ.get("CLAUDE_MEM_URL") or "http://127.0.0.1:37999").rstrip("/")
        self._project = self._make_project_id()

    def _proj_marker_file(self) -> Path:
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        return self.state_dir / f".claude_mem_proj_{repo_hash}"

    def _make_project_id(self) -> str:
        marker = self._proj_marker_file()
        if marker.is_file():
            saved = marker.read_text(encoding="utf-8").strip()
            if saved:
                return saved
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        state_hash = hashlib.sha256(str(self.state_dir).encode()).hexdigest()[:8]
        return f"cm_{state_hash}_{repo_hash}"

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        import json
        import urllib.request

        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"{self._base_url}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def preflight(self) -> tuple[bool, str]:
        try:
            data = self._req("GET", "/api/health")
            if data.get("status") == "ok":
                return True, f"claude-mem {data.get('version', 'unknown')} at {self._base_url}"
            return False, f"claude-mem unhealthy: {data}"
        except Exception as exc:
            return False, f"claude-mem worker not reachable at {self._base_url}: {exc}"

    def reset(self) -> None:
        super().reset()
        self._ensure_owned_state_dir()
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        self._project = f"cm_{int(time.time() * 1000000) % 100000000}_{repo_hash}"
        self._proj_marker_file().write_text(self._project, encoding="utf-8")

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
        title = str(text).strip().splitlines()[0][:80] if str(text).strip() else "memory"
        res = self._req(
            "POST",
            "/api/memory/save",
            {"text": str(text)[:4000], "title": title, "project": self._project},
        )
        return str(res.get("id") or source_id or "")

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        import urllib.parse

        t0 = time.perf_counter()
        # Extract clean keywords for claude-mem FTS/semantic search
        terms = [t for t in re.findall(r"[A-Za-z0-9_./:-]{2,}", query) if len(t) >= 2][:12]
        q_str = " ".join(terms) if terms else query[:200]
        qs = urllib.parse.urlencode({"query": q_str, "project": self._project, "limit": max(1, int(limit))})
        search_res = self._req("GET", f"/api/search?{qs}")
        # Parse observation IDs (#123) returned by layer-1 search
        text_blobs = []
        for c in (search_res.get("content") or []):
            if isinstance(c, dict) and c.get("text"):
                text_blobs.append(str(c["text"]))
        joined = "\n".join(text_blobs)
        ids = [int(m) for m in dict.fromkeys(re.findall(r"\|\s*#(\d+)\s*\|", joined))][: max(1, int(limit))]
        items: list[dict[str, Any]] = []
        used = 0
        budget = 1200 if self.max_tokens is None else self.max_tokens
        if ids:
            obs_list = self._req("POST", "/api/observations/batch", {"ids": ids})
            if isinstance(obs_list, list):
                for obs in obs_list:
                    content = str(obs.get("narrative") or obs.get("text") or obs.get("title") or "").strip()
                    if not content:
                        continue
                    rem = budget - used
                    if rem < 8:
                        break
                    max_chars = max(0, (rem - 4) * 4)
                    excerpt = content[:max_chars] if len(content) > max_chars else content
                    est = max(1, (len(excerpt) + 3) // 4 + 4)
                    if used + est > budget:
                        continue
                    items.append({"id": str(obs.get("id") or "cm"), "text": excerpt})
                    used += est
        ms = (time.perf_counter() - t0) * 1000.0
        return RecallOutput(items=items, estimated_tokens=used, latency_ms=ms)

    def forget(self, record_id: str, revision: int = 1) -> bool:
        try:
            self._req("DELETE", f"/api/observation/{record_id}")
            return True
        except Exception:
            return False


class HindsightAdapter(MemoryAdapter):
    """Real `vectorize-io/hindsight` Docker API adapter (`hindsight-client` SDK)."""

    name = "hindsight"
    tier = 1
    default_max_tokens = 1200

    def __init__(self, *args, base_url: str | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._base_url = (base_url or os.environ.get("HINDSIGHT_URL") or "http://127.0.0.1:8888").rstrip("/")
        self._client = None
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        state_hash = hashlib.sha256(str(self.state_dir).encode()).hexdigest()[:8]
        self._bank_id = f"hs_{state_hash}_{repo_hash}"
        self._doc_seq = 0

    def _ensure_open(self):
        if self._client is None:
            from hindsight_client import Hindsight

            self._client = Hindsight(base_url=self._base_url)
        return self._client

    def preflight(self) -> tuple[bool, str]:
        import urllib.request

        try:
            with urllib.request.urlopen(f"{self._base_url}/health", timeout=5) as r:
                if r.status == 200:
                    return True, f"Hindsight healthy at {self._base_url}"
            return False, f"Hindsight unhealthy at {self._base_url}"
        except Exception as exc:
            return False, f"Hindsight not reachable at {self._base_url}: {exc}"

    def reset(self) -> None:
        try:
            self._ensure_open().delete_bank(bank_id=self._bank_id)
        except Exception:
            pass
        super().reset()
        self._doc_seq = 0

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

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
        c = self._ensure_open()
        self._doc_seq += 1
        doc_id = source_id or f"doc-{self._doc_seq}"
        c.retain(bank_id=self._bank_id, content=str(text)[:4000], document_id=doc_id)
        return doc_id

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        c = self._ensure_open()
        t0 = time.perf_counter()
        try:
            res = c.recall(bank_id=self._bank_id, query=str(query)[:1500])
        except Exception as exc:
            if "404" in str(exc) or "not found" in str(exc).lower():
                return RecallOutput(items=[], estimated_tokens=0, latency_ms=(time.perf_counter() - t0) * 1000.0)
            raise
        ms = (time.perf_counter() - t0) * 1000.0
        rows = getattr(res, "results", None) or []
        budget = 1200 if self.max_tokens is None else self.max_tokens
        items: list[dict[str, Any]] = []
        used = 0
        for row in rows[: max(1, int(limit))]:
            content = str(getattr(row, "text", None) or "").strip()
            if not content:
                continue
            rem = budget - used
            if rem < 8:
                break
            max_chars = max(0, (rem - 4) * 4)
            excerpt = content[:max_chars] if len(content) > max_chars else content
            est = max(1, (len(excerpt) + 3) // 4 + 4)
            if used + est > budget:
                continue
            items.append({"id": str(getattr(row, "id", None) or "hs"), "text": excerpt})
            used += est
        return RecallOutput(items=items, estimated_tokens=used, latency_ms=ms)

    def forget(self, record_id: str, revision: int = 1) -> bool:
        c = self._ensure_open()
        try:
            c.delete_documents(bank_id=self._bank_id, document_ids=[str(record_id)])
            time.sleep(0.5)
            return True
        except Exception:
            return False


class ClickHouseLoomAdapter(MemoryAdapter):
    """Real `ClickHouse/loom` v1.4.2 Docker server adapter (`clickhouse-loom` SyncAgent)."""

    name = "clickhouse_loom"
    tier = 1
    default_max_tokens = 1200

    def __init__(self, *args, base_url: str | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._base_url = (base_url or os.environ.get("LOOM_URL") or "http://127.0.0.1:7777").rstrip("/")
        self._agent = None
        self._namespace = self._load_or_init_namespace()
        self._seq = 0

    def _ns_marker_file(self) -> Path:
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        return self.state_dir / f".loom_ns_{repo_hash}"

    def _load_or_init_namespace(self) -> str:
        marker = self._ns_marker_file()
        if marker.is_file():
            saved = marker.read_text(encoding="utf-8").strip()
            if saved:
                return saved
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        state_hash = hashlib.sha256(str(self.state_dir).encode()).hexdigest()[:8]
        return f"lm_{state_hash}_{repo_hash}"

    def _ensure_open(self):
        if self._agent is None:
            from loom import SyncAgent

            self._agent = SyncAgent(
                base_url=self._base_url,
                org=self._namespace,
                namespace=self._namespace,
                agent=self.agent_id,
                coalesce_sets=False,
                pacing=False,
            )
            self._agent.__enter__()
        return self._agent

    def preflight(self) -> tuple[bool, str]:
        try:
            a = self._ensure_open()
            a.memory.list(limit=1)
            return True, f"ClickHouse Loom ready at {self._base_url}"
        except Exception as exc:
            return False, f"ClickHouse Loom not reachable at {self._base_url}: {exc}"

    def reset(self) -> None:
        self.close()
        super().reset()
        self._ensure_owned_state_dir()
        repo_hash = hashlib.sha256(str(self.repo_root).encode()).hexdigest()[:10]
        self._namespace = f"lm_{int(time.time() * 1000000) % 1000000000}_{repo_hash}"
        self._ns_marker_file().write_text(self._namespace, encoding="utf-8")
        self._seq = 0

    def close(self) -> None:
        if self._agent is not None:
            try:
                self._agent.__exit__(None, None, None)
            except Exception:
                pass
            self._agent = None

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
        a = self._ensure_open()
        self._seq += 1
        key = source_id or f"mem_{self._seq}"
        kwargs: dict[str, Any] = {}
        if ttl_seconds is not None and ttl_seconds > 0:
            kwargs["ttl_seconds"] = int(ttl_seconds)
        try:
            a.memory.set(key, str(text)[:4000], **kwargs)
        except TypeError:
            a.memory.set(key, str(text)[:4000])
        except Exception as exc:
            if "previous deletion" in str(exc).lower() or "VALIDATION_FAILED" in str(exc):
                return None
            raise
        return key

    def recall(
        self,
        query: str,
        *,
        paths: Iterable[str] = (),
        symbols: Iterable[str] = (),
        limit: int = 5,
    ) -> RecallOutput:
        a = self._ensure_open()
        t0 = time.perf_counter()
        hits = a.memory.search(str(query)[:1500], top_k=max(1, int(limit))) or []
        ms = (time.perf_counter() - t0) * 1000.0
        budget = 1200 if self.max_tokens is None else self.max_tokens
        items: list[dict[str, Any]] = []
        used = 0
        for hit in hits:
            content = str(getattr(hit, "content_excerpt", None) or getattr(hit, "value", None) or "").strip()
            if not content:
                continue
            rem = budget - used
            if rem < 8:
                break
            max_chars = max(0, (rem - 4) * 4)
            excerpt = content[:max_chars] if len(content) > max_chars else content
            est = max(1, (len(excerpt) + 3) // 4 + 4)
            if used + est > budget:
                continue
            items.append({"id": str(getattr(hit, "memory_key", None) or "loom"), "text": excerpt})
            used += est
        return RecallOutput(items=items, estimated_tokens=used, latency_ms=ms)

    def forget(self, record_id: str, revision: int = 1) -> bool:
        a = self._ensure_open()
        try:
            return bool(a.memory.delete(str(record_id)))
        except Exception:
            return False
