"""Zero-dependency incremental SQLite symbol & import graph over tracked Git files.

Scales to 5,000+ file repositories without third-party dependencies by caching
(path, mtime_ns, size, blob_oid, symbols, raw_imports) in SQLite, using an
lstat fast-path for unchanged files, and resolving raw import specs against the
current tracked file set so newly added dependencies appear immediately.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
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


def _extract_file_entry(name: str, text: str) -> tuple[list[str], list[str]]:
    """Extract declarations and unresolved import specifiers from *text*."""
    path = Path(name)
    decls = list(dict.fromkeys(DECL.findall(text)))[:160]
    raw_specs: list[str] = []
    suffix = path.suffix.lower()
    if suffix in {".py", ".pyi"}:
        for from_mod, imp_list in PY_IMPORT_RE.findall(text):
            if from_mod:
                raw_specs.append(from_mod.strip())
            if imp_list:
                for part in imp_list.split(","):
                    mod = part.strip().split(" as ")[0].strip()
                    if mod:
                        raw_specs.append(mod)
    elif suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
        for mod in JS_IMPORT_RE.findall(text):
            if mod.strip():
                raw_specs.append(mod.strip())
    elif suffix == ".go":
        for mod in GO_IMPORT_RE.findall(text):
            last = mod.rsplit("/", 1)[-1].strip()
            if last:
                raw_specs.append(last)
    elif suffix == ".rs":
        for mod in RUST_MOD_RE.findall(text):
            head = mod.split("::")[0].strip()
            if head:
                raw_specs.append(head)
    return decls, list(dict.fromkeys(raw_specs))


def _resolve_imports(name: str, raw_specs: Iterable[str], known: set[str]) -> list[str]:
    path = Path(name)
    targets: set[str] = set()
    for spec in raw_specs:
        targets.update(_module_to_candidates(path, spec, known))
    targets.discard(name)
    return sorted(targets)


def _open_cache(cache_db: Path) -> sqlite3.Connection:
    cache_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache_db))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS file_graph_v3 (
            path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            ctime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            ino INTEGER NOT NULL,
            blob_oid TEXT NOT NULL,
            symbols_json TEXT NOT NULL,
            raw_imports_json TEXT NOT NULL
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
    truncated = False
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
        if len(tracked) >= max_files:
            truncated = True
            break
        tracked.append(name)

    known = set(tracked)
    conn = _open_cache(Path(cache_db)) if cache_db else None
    cached: dict[str, tuple[int, int, int, int, str, list[str], list[str]]] = {}
    if conn is not None:
        for p, mtime_ns, ctime_ns, size, ino, oid, s_json, i_json in conn.execute(
            "SELECT path, mtime_ns, ctime_ns, size, ino, blob_oid, symbols_json, raw_imports_json "
            "FROM file_graph_v3"
        ):
            cached[p] = (mtime_ns, ctime_ns, size, ino, oid, json.loads(s_json), json.loads(i_json))

    symbols_by_file: dict[str, list[str]] = {}
    files_by_symbol: dict[str, list[str]] = {}
    imports: dict[str, set[str]] = {p: set() for p in tracked}
    imported_by: dict[str, set[str]] = {p: set() for p in tracked}
    parsed_count = 0
    cache_hits = 0
    updates: list[tuple[str, int, int, int, int, str, str, str]] = []

    remaining = max(0, min(int(max_bytes), 64 * 1024 * 1024))
    root_prefix = str(root_path) + os.sep
    for name in tracked:
        try:
            st = os.lstat(root_prefix + name)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            continue

        entry = cached.get(name)
        if (
            entry is not None
            and entry[0] == st.st_mtime_ns
            and entry[1] == st.st_ctime_ns
            and entry[2] == st.st_size
            and entry[3] == st.st_ino
        ):
            decls, raw_specs = entry[5], entry[6]
            cache_hits += 1
        else:
            try:
                oid = git_blob_sha1(root_path, name)
            except ValueError:
                continue
            if not oid:
                continue
            if entry is not None and entry[4] == oid:
                decls, raw_specs = entry[5], entry[6]
                cache_hits += 1
                if conn is not None:
                    updates.append(
                        (
                            name,
                            st.st_mtime_ns,
                            st.st_ctime_ns,
                            st.st_size,
                            st.st_ino,
                            oid,
                            json.dumps(decls),
                            json.dumps(raw_specs),
                        )
                    )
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
                decls, raw_specs = _extract_file_entry(name, text)
                parsed_count += 1
                if conn is not None:
                    updates.append(
                        (
                            name,
                            st.st_mtime_ns,
                            st.st_ctime_ns,
                            st.st_size,
                            st.st_ino,
                            oid,
                            json.dumps(decls),
                            json.dumps(raw_specs),
                        )
                    )

        symbols_by_file[name] = decls
        for sym in decls:
            files_by_symbol.setdefault(sym.casefold(), []).append(name)
        tgts = _resolve_imports(name, raw_specs, known) if raw_specs else []
        imports[name] = set(tgts)
        for tgt in tgts:
            imported_by.setdefault(tgt, set()).add(name)

    if conn is not None:
        try:
            stale_paths = set(cached) - known
            if stale_paths:
                conn.executemany(
                    "DELETE FROM file_graph_v3 WHERE path = ?", [(p,) for p in stale_paths]
                )
            if updates:
                conn.executemany(
                    "INSERT OR REPLACE INTO file_graph_v3"
                    "(path, mtime_ns, ctime_ns, size, ino, blob_oid, symbols_json, raw_imports_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    updates,
                )
            conn.commit()
        finally:
            conn.close()

    return {
        "files_indexed": len(symbols_by_file),
        "truncated": truncated,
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
    """Return dependency-related repository files for given *paths* and/or *symbols*."""
    graph = build_symbol_graph(root, cache_db=cache_db)
    imports = graph["imports"]
    imported_by = graph["imported_by"]
    files_by_symbol = graph["files_by_symbol"]

    seeds: list[str] = []
    matched_symbols: dict[str, list[str]] = {}
    for p in paths:
        norm = Path(str(p)).as_posix().lstrip("./")
        if norm in graph["symbols_by_file"] and norm not in seeds:
            seeds.append(norm)
    for sym in symbols:
        key = str(sym).strip().casefold()
        if not key:
            continue
        found = files_by_symbol.get(key, [])
        if found:
            matched_symbols[str(sym)] = found[:5]
            for f in found:
                if f not in seeds:
                    seeds.append(f)

    max_depth = max(0, min(int(depth), 2))
    visited = set(seeds)
    frontier = list(seeds)
    related: list[str] = []
    for _ in range(max_depth):
        next_frontier: list[str] = []
        for node in frontier:
            neighbors = [*imports.get(node, ()), *imported_by.get(node, ())]
            for nb in neighbors:
                if nb not in visited:
                    visited.add(nb)
                    related.append(nb)
                    next_frontier.append(nb)
        frontier = next_frontier

    return {
        "untrusted_data": True,
        "files_indexed": graph["files_indexed"],
        "truncated": graph["truncated"],
        "cache_hits": graph["cache_hits"],
        "parsed_files": graph["parsed_files"],
        "anchors": seeds,
        "related_paths": related[: max(0, min(int(limit), 25))],
        "matched_symbols": matched_symbols,
    }
