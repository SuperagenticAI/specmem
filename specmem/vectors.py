"""Opt-in disposable indexes. SQLite owns authorization, evidence and lifecycle."""

import fcntl
import hashlib
import json
import math
import os
import shutil
import tempfile
import time
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .backends import BACKENDS, Backend


@dataclass(frozen=True)
class Vectors:
    model_id: str
    embed: Callable
    backend: Backend = BACKENDS["flat"]
    min_score: float = 0.5

    def __post_init__(self):
        if not self.model_id.strip() or not 0 <= self.min_score <= 1:
            raise ValueError("Provide a versioned model ID and cosine threshold in [0,1]")

    def encode(self, texts):
        vectors = []
        for raw in self.embed(texts):
            values = list(map(float, raw))
            norm = math.hypot(*values)
            if not norm or not math.isfinite(norm) or (vectors and len(values) != len(vectors[0])):
                raise ValueError("Expected finite nonzero embeddings of consistent size")
            vectors.append([v / norm for v in values])
        if len(vectors) != len(texts):
            raise ValueError("Expected one embedding per input")
        return vectors


def local_model(path, backend):
    folder = Path(path).expanduser().resolve()
    model = None

    def embed(texts):
        nonlocal model
        if not folder.is_dir():
            raise ValueError("Supply an existing local Sentence Transformers directory")
        if model is None:
            from sentence_transformers import SentenceTransformer

            model = SentenceTransformer(str(folder), local_files_only=True, trust_remote_code=False)
        return model.encode(texts, show_progress_bar=False)

    return Vectors(str(folder), embed, BACKENDS[backend])


def _directory(memory):
    agent = hashlib.sha256(memory.agent.encode()).hexdigest()
    return memory.store.db_path.with_suffix(".vectors-" + agent)


@contextmanager
def _lock(folder):
    if folder.is_symlink():
        raise ValueError("Invalid vector directory")
    folder.mkdir(exist_ok=True, mode=0o700)
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _clear(folder, keep=None):
    (folder / "active.json").unlink(missing_ok=True)
    for child in folder.glob("index-*"):
        if child != keep and child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)


def purge(memory):
    folder = _directory(memory)
    if folder.exists():
        try:
            with _lock(folder):
                _clear(folder)
        except (ValueError, OSError):
            warnings.warn(
                "Memory changed. Remove residual vector files from " + str(folder), RuntimeWarning
            )


def _identity(memory):
    config = memory.vectors
    return dict(
        generation=memory.store.generation(),
        backend=config.backend.name,
        model=hashlib.sha256(config.model_id.encode()).hexdigest(),
    )


def _active(folder, identity):
    manifest = folder / "active.json"
    if not manifest.exists():
        return None
    info = json.loads(manifest.read_text())
    if info["identity"] != identity:
        return None
    path = folder / info["name"]
    if (
        path.parent != folder
        or not path.name.startswith("index-")
        or path.is_symlink()
        or not path.is_dir()
    ):
        return None
    return path, info


def index(memory, force=False):
    if memory.vectors is None:
        raise ValueError("Choose a local model or provide a Vectors configuration")
    folder = _directory(memory)
    with _lock(folder):
        identity = _identity(memory)
        if not force and (current := _active(folder, identity)):
            return dict(indexed=current[1]["count"], reused=True)
    now = time.time()
    records = [
        r
        for r in memory.store.export_portable(allowed_scopes=memory.scopes)["records"]
        if r["status"] == "accepted"
        and r.get("scope") != "task"
        and not (
            isinstance((r.get("metadata") or {}).get("expires_at"), (int, float))
            and (r.get("metadata") or {})["expires_at"] <= now
        )
    ]
    rows = []
    if records:
        vectors = memory.vectors.encode([r["text"] for r in records])
        rows = [dict(id=r["id"], vector=v) for r, v in zip(records, vectors, strict=True)]
    with _lock(folder):
        if _identity(memory) != identity:
            raise ValueError("Memory changed during embedding. Retry.")
        path = Path(tempfile.mkdtemp(prefix="index-", dir=folder))
        try:
            if rows:
                memory.vectors.backend.build(path, rows)
            if _identity(memory) != identity:
                raise ValueError("Memory changed during indexing. Retry.")
            info = dict(
                identity=identity,
                name=path.name,
                count=len(rows),
                dimensions=len(rows[0]["vector"]) if rows else 0,
            )
            _clear(folder, keep=path)
            temp = folder / "pending.json"
            temp.write_text(json.dumps(info))
            temp.replace(folder / "active.json")
        except Exception:
            shutil.rmtree(path, ignore_errors=True)
            raise
        return dict(indexed=len(rows), reused=False)


def candidates(memory, query):
    folder = _directory(memory)
    if not folder.exists() or not query.strip():
        return (), None
    try:
        with _lock(folder):
            identity = _identity(memory)
            current = _active(folder, identity)
            if not current or not current[1]["count"]:
                return (), None
            path, info = current
            config = memory.vectors
        vector = config.encode([query])[0]
        with _lock(folder):
            if identity != _identity(memory) or _active(folder, identity) != current:
                return (), None
            if len(vector) != info["dimensions"]:
                raise ValueError("Model dimensions changed")
            hits = config.backend.search(path, vector, min(info["count"], 100))
            return tuple(
                rid
                for rid, score in hits
                if isinstance(rid, str) and math.isfinite(score) and score >= config.min_score
            ), identity["generation"]
    except Exception as exc:
        warnings.warn(
            f"Vector lookup unavailable ({type(exc).__name__}). Using lexical search.",
            RuntimeWarning,
        )
        return (), None
