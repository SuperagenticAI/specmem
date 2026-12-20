"""Zero-dependency incremental SQLite symbol & import graph over tracked Git files.

Scales to 5,000+ file repositories without third-party dependencies by caching
(path, blob_oid, symbols, imports) in a local SQLite table and re-parsing only
modified files.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
from pathlib import Path
from typing import Iterable

from .code import DECL, MAX_FILE, PRIVATE, SKIP, SOURCE, _read
from .freshness import git_blob_sha1

PY_IMPORT_RE = re.compile(
    r"^[ \t]*(?:from[ \t]+([\w.]+)[ \t]+import|import[ \t]+([\w., \t]+))",
    re.MULTILINE,
)
JS_IMPORT_RE = re.compile(
    r"""(?:import\s+.*?\s+from\s+|require\()\s*['"]([^'"]+)['"]""",
    re.MULTILINE,
)
GO_IMPORT_RE = re.compile(r'^\s*"([^"]+)"', re.MULTILINE)
RUST_MOD_RE = re.compile(r"^\s*(?:pub\s+)?(?:mod|use)\s+([\w:]+)", re.MULTILINE)


def _module_to_candidates(src_path: Path, raw_mod: str, known: set[str]) -> list[str]:
    cleaned = raw_mod.strip()
    if not cleaned:
        return []
    hits: list[str] = []
    if cleaned.startswith("."):
        dots = len(cleaned) - len(cleaned.lstrip("."))
        rest = cleaned.lstrip(".")
        base = src_path.parent
        for _ in range(max(dots - 1, 0)):
            base = base.parent
        rel_parts = rest.replace(".", "/").lstrip("/")
        stem = (base / rel_parts).as_posix() if rel_parts else base.as_posix()
        for suffix in (".py", "/__init__.py", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.js"):
            cand = f"{stem}{suffix}".lstrip("./")
            if cand in known:
                hits.append(cand)
    else:
        rel = cleaned.replace("::", "/").replace(".", "/")
        for prefix in ("", "src/"):
            for suffix in (
                ".py",
                "/__init__.py",
                ".ts",
                ".tsx",
                ".js",
                ".swift",
                ".go",
                ".rs",
                "/mod.rs",
            ):
                cand = f"{prefix}{rel}{suffix}"
                if cand in known:
                    hits.append(cand)
    return hits


def _parse_file_entry(name: str, text: str, known: set[str]) -> tuple[list[str], list[str]]:
    path = Path(name)
    decls = list(dict.fromkeys(DECL.findall(text)))[:160]
    targets: set[str] = set()
    suffix = path.suffix.lower()
    if suffix in {".py", ".pyi"}:
        for from_mod, imp_list in PY_IMPORT_RE.findall(text):
            if from_mod:
                targets.update(_module_to_candidates(path, from_mod, known))
            if imp_list:
                for part in imp_list.split(","):
                    mod = part.strip().split(" as ")[0].strip()
                    targets.update(_module_to_candidates(path, mod, known))
    elif suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
        for mod in JS_IMPORT_RE.findall(text):
            targets.update(_module_to_candidates(path, mod, known))
    elif suffix == ".go":
        for mod in GO_IMPORT_RE.findall(text):
            last = mod.rsplit("/", 1)[-1]
            targets.update(_module_to_candidates(path, last, known))
    elif suffix == ".rs":
        for mod in RUST_MOD_RE.findall(text):
            targets.update(_module_to_candidates(path, mod.split("::")[0], known))
    targets.discard(name)
    return decls, sorted(targets)


def _open_cache(cache_db: Path) -> sqlite3.Connection:
    cache_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache_db))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS file_graph (
            path TEXT PRIMARY KEY,
            blob_oid TEXT NOT NULL,
            symbols_json TEXT NOT NULL,
            imports_json TEXT NOT NULL
        )
        """
    )
    return conn


def build_symbol_graph(
    root: str | Path,
    *,
    max_files: int = 5000,
    max_bytes: int = 64 * 1024 * 1024,
    cache_db: str | Path | None = None,
) -> dict:
    """Build (or incrementally update) the symbol & local import graph from tracked files."""
    root_path = Path(root).resolve()
    result = subprocess.run(
        ["git", "-C", str(root_path), "ls-files", "--cached", "-z"],
        capture_output=True,
        timeout=10,
        check=True,
    )
    tracked: list[str] = []
    for raw in dict.fromkeys(result.stdout.split(b"\0")):
        if not raw:
            continue
        try:
            name = raw.decode()
        except UnicodeError:
            continue
        path = Path(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.suffix[1:].lower() not in SOURCE
            or SKIP.intersection(p.lower() for p in path.parts)
            or PRIVATE.search(name)
            or ".min." in name
            or any(ord(c) < 32 for c in name)
        ):
            continue
        tracked.append(name)
        if len(tracked) >= max_files:
            break

    known = set(tracked)
    conn = _open_cache(Path(cache_db)) if cache_db else None
    cached: dict[str, tuple[str, list[str], list[str]]] = {}
    if conn is not None:
        for p, oid, s_json, i_json in conn.execute(
            "SELECT path, blob_oid, symbols_json, imports_json FROM file_graph"
        ):
            cached[p] = (oid, json.loads(s_json), json.loads(i_json))

    symbols_by_file: dict[str, list[str]] = {}
    files_by_symbol: dict[str, list[str]] = {}
    imports: dict[str, set[str]] = {p: set() for p in tracked}
    imported_by: dict[str, set[str]] = {p: set() for p in tracked}
    parsed_count = 0
    cache_hits = 0
    updates: list[tuple[str, str, str, str]] = []

    remaining = max(0, min(int(max_bytes), 64 * 1024 * 1024))
    for name in tracked:
        try:
            oid = git_blob_sha1(root_path, name)
        except ValueError:
            continue
        if not oid:
            continue

        entry = cached.get(name)
        if entry is not None and entry[0] == oid:
            decls, tgts = entry[1], [t for t in entry[2] if t in known]
            cache_hits += 1
        else:
            path = Path(name)
            try:
                data = _read(root_path, path, min(MAX_FILE, remaining))
                if data is None or len(data) > remaining or b"\x00" in data:
                    continue
                remaining -= len(data)
                text = data.decode()
            except (OSError, UnicodeError):
                continue
            decls, tgts = _parse_file_entry(name, text, known)
            parsed_count += 1
            if conn is not None:
                updates.append((name, oid, json.dumps(decls), json.dumps(tgts)))

        symbols_by_file[name] = decls
        for sym in decls:
            files_by_symbol.setdefault(sym.casefold(), []).append(name)
        imports[name] = set(tgts)
        for tgt in tgts:
            imported_by.setdefault(tgt, set()).add(name)

    if conn is not None:
        try:
            stale_paths = set(cached) - known
            if stale_paths:
                conn.executemany(
                    "DELETE FROM file_graph WHERE path = ?", [(p,) for p in stale_paths]
                )
            if updates:
                conn.executemany(
                    "INSERT OR REPLACE INTO file_graph(path, blob_oid, symbols_json, imports_json) VALUES (?, ?, ?, ?)",
                    updates,
                )
            conn.commit()
        finally:
            conn.close()

    return {
        "files_indexed": len(symbols_by_file),
        "parsed_files": parsed_count,
        "cache_hits": cache_hits,
        "symbols_by_file": symbols_by_file,
        "files_by_symbol": files_by_symbol,
        "imports": {k: sorted(v) for k, v in imports.items() if v},
        "imported_by": {k: sorted(v) for k, v in imported_by.items() if v},
    }


def related_files(
    root: str | Path,
    *,
    paths: Iterable[str] = (),
    symbols: Iterable[str] = (),
    depth: int = 1,
    limit: int = 10,
    cache_db: str | Path | None = None,
) -> dict:
    """Return coupled neighbor files (imports + reverse importers + symbol definitions)."""
    graph = build_symbol_graph(root, cache_db=cache_db)
    anchors: list[str] = []
    seen_anchors: set[str] = set()
    for p in paths:
        norm = str(p).strip().lstrip("./")
        if norm and norm not in seen_anchors:
            seen_anchors.add(norm)
            anchors.append(norm)

    matched_symbols: dict[str, list[str]] = {}
    for sym in symbols:
        key = str(sym).strip().casefold()
        if not key:
            continue
        owners = graph["files_by_symbol"].get(key) or []
        if owners:
            matched_symbols[str(sym).strip()] = list(owners)
            for owner in owners:
                if owner not in seen_anchors:
                    seen_anchors.add(owner)
                    anchors.append(owner)

    frontier = set(anchors)
    visited = set(anchors)
    related: list[str] = []
    hops = max(0, min(int(depth), 2))
    for _ in range(hops):
        next_frontier: set[str] = set()
        for node in sorted(frontier):
            neighbors = set(graph["imports"].get(node, ())) | set(
                graph["imported_by"].get(node, ())
            )
            for nb in sorted(neighbors):
                if nb not in visited:
                    visited.add(nb)
                    next_frontier.add(nb)
                    related.append(nb)
        frontier = next_frontier
        if not frontier or len(related) >= limit:
            break

    return {
        "untrusted_data": True,
        "files_indexed": graph["files_indexed"],
        "cache_hits": graph["cache_hits"],
        "parsed_files": graph["parsed_files"],
        "anchors": anchors,
        "related_paths": related[: max(0, min(int(limit), 25))],
        "matched_symbols": matched_symbols,
    }
