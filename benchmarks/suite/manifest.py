"""Frozen benchmark manifest loader, SHA-256 verifier, anti-leakage filter, and checkout sanitizer."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

SUITE_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = SUITE_DIR / "manifest.json"
SHA256_PATH = SUITE_DIR / "manifest.sha256"

_FORBIDDEN_DIR_NAMES = frozenset({"tests", "test", "answers", "hidden_tests", "eval_tests"})


def compute_manifest_sha256(path: Path = MANIFEST_PATH) -> str:
    """Return canonical SHA-256 hex digest of *manifest.json* bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    """Load and validate structural integrity of the benchmark manifest."""
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in (
        "suite_version",
        "candidate",
        "tracks",
        "benchmarks",
        "competitors",
        "specmem_ablations",
        "exclusions",
        "budget_modes",
    ):
        if key not in data:
            raise ValueError(f"Manifest missing required top-level key: {key}")
    return data


def verify_manifest_lock(
    manifest_path: Path = MANIFEST_PATH,
    lock_path: Path = SHA256_PATH,
) -> dict[str, Any]:
    """Verify manifest.json matches the frozen SHA-256 lock file."""
    if not lock_path.exists():
        raise ValueError(f"Missing frozen manifest lock file: {lock_path}")
    expected = lock_path.read_text(encoding="utf-8").strip().split()[0].lower()
    actual = compute_manifest_sha256(manifest_path).lower()
    if actual != expected:
        raise ValueError(
            f"Manifest SHA-256 mismatch! expected={expected} actual={actual}. "
            "Refusing to run an unfrozen or modified benchmark manifest."
        )
    return {"verified": True, "sha256": actual, "manifest": str(manifest_path)}


def is_excluded_path(rel_path: str, manifest: dict[str, Any] | None = None) -> bool:
    """Return True if *rel_path* matches hidden-test, answer, secret, or traversal rules."""
    raw = str(rel_path or "")
    if not raw or "\x00" in raw:
        return True
    p = Path(raw)
    if p.is_absolute() or ".." in p.parts:
        return True
    norm = p.as_posix()
    while norm.startswith("./"):
        norm = norm[2:]
    parts = [part for part in norm.split("/") if part]
    if any(part.lower() in _FORBIDDEN_DIR_NAMES for part in parts[:-1]):
        return True
    if any(part.lower() in _FORBIDDEN_DIR_NAMES for part in parts):
        return True

    data = manifest if manifest is not None else load_manifest()
    globs = data.get("exclusions", {}).get("forbidden_index_globs", ())
    for pattern in globs:
        if fnmatch.fnmatch(norm, pattern):
            return True
        if any(fnmatch.fnmatch(part, pattern) for part in parts):
            return True
        # Match nested directory globs like "tests/*" against any subpath suffix.
        for idx in range(len(parts)):
            sub = "/".join(parts[idx:])
            if fnmatch.fnmatch(sub, pattern):
                return True
    return False


def _tracked_allowed_files(source_repo: Path, manifest: dict[str, Any] | None = None) -> list[str]:
    """Return sorted Git-tracked, non-excluded, non-symlink relative paths in *source_repo*."""
    src = Path(source_repo).resolve()
    res = subprocess.run(
        ["git", "-C", str(src), "ls-files", "--cached", "-z"],
        capture_output=True,
        check=True,
        timeout=10,
    )
    allowed: list[str] = []
    for raw in dict.fromkeys(res.stdout.split(b"\0")):
        if not raw:
            continue
        try:
            rel = raw.decode("utf-8")
        except UnicodeError:
            continue
        if is_excluded_path(rel, manifest):
            continue
        fpath = src / rel
        if fpath.is_symlink():
            continue
        allowed.append(rel)
    allowed.sort()
    return allowed


def visible_tree_digest(repo_root: Path, manifest: dict[str, Any] | None = None) -> str:
    """Compute a deterministic SHA-256 digest of all tracked, allowed working-tree files."""
    src = Path(repo_root).resolve()
    h = hashlib.sha256()
    for rel in _tracked_allowed_files(src, manifest):
        fpath = src / rel
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        if fpath.is_file() and not fpath.is_symlink():
            h.update(fpath.read_bytes())
        else:
            h.update(b"<MISSING>")
        h.update(b"\0")
    return h.hexdigest()


def materialize_sanitized_checkout(
    source_repo: Path,
    dest_repo: Path,
    manifest: dict[str, Any] | None = None,
) -> Path:
    """Create a NEW clean Git checkout containing ONLY Git-tracked, non-excluded files
    with zero original Git history. Refuses preexisting destinations."""
    src = Path(source_repo).resolve()
    dst = Path(dest_repo).resolve()
    if dst.exists():
        raise FileExistsError(f"Refusing to overwrite preexisting destination: {dst}")
    if dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError("Sanitized destination must not overlap source repository")
    dst.mkdir(parents=True, exist_ok=False)

    for rel in _tracked_allowed_files(src, manifest):
        src_file = src / rel
        if not src_file.is_file() or src_file.is_symlink():
            continue
        out_file = dst / rel
        out_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, out_file)

    subprocess.run(["git", "init", "-q", str(dst)], check=True)
    subprocess.run(["git", "-C", str(dst), "config", "user.email", "bench@example.com"], check=True)
    subprocess.run(["git", "-C", str(dst), "config", "user.name", "Bench"], check=True)
    subprocess.run(["git", "-C", str(dst), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(dst), "commit", "-q", "--allow-empty", "-m", "sanitized snapshot"],
        check=True,
    )
    return dst


def sync_sanitized_checkout(
    source_repo: Path,
    sanitized_repo: Path,
    manifest: dict[str, Any] | None = None,
) -> None:
    """Mirror live working-tree edits & deletions of tracked allowed files into *sanitized_repo*."""
    src = Path(source_repo).resolve()
    dst = Path(sanitized_repo).resolve()
    allowed = _tracked_allowed_files(src, manifest)
    allowed_set = set(allowed)

    # Remove tracked files in dst that are no longer tracked/allowed in src.
    dst_tracked = subprocess.run(
        ["git", "-C", str(dst), "ls-files", "--cached", "-z"],
        capture_output=True,
        check=True,
        timeout=10,
    ).stdout.split(b"\0")
    for raw in dst_tracked:
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="ignore")
        if rel not in allowed_set:
            target = dst / rel
            if target.exists():
                target.unlink()

    newly_added: list[str] = []
    for rel in allowed:
        src_file = src / rel
        dst_file = dst / rel
        if src_file.is_file() and not src_file.is_symlink():
            existed = dst_file.exists()
            data = src_file.read_bytes()
            if not existed or dst_file.read_bytes() != data:
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                dst_file.write_bytes(data)
                if not existed:
                    newly_added.append(rel)
        elif dst_file.exists():
            dst_file.unlink()
    if newly_added:
        subprocess.run(["git", "-C", str(dst), "add", *newly_added], check=True)
