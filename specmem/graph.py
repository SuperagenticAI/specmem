"""Zero-dependency incremental symbol & import graph over tracked Git files.

Enables dependency-aware memory recall (1-hop coupled files & symbol definitions)
without requiring tree-sitter, embeddings, or an external graph database.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Iterable

from .code import DECL, MAX_FILE, PRIVATE, SKIP, SOURCE, _read

PY_IMPORT_RE = re.compile(
    r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.,\s]+))",
    re.MULTILINE,
)
JS_IMPORT_RE = re.compile(
    r"""(?:import\s+.*?\s+from\s+|require\()\s*['"]([^'"]+)['"]""",
    re.MULTILINE,
)


def _module_to_candidates(src_path: Path, raw_mod: str, known: set[str]) -> list[str]:
    cleaned = raw_mod.strip()
    if not cleaned:
        return []
    hits: list[str] = []
    # Relative JS/TS or Python dotted imports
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
        rel = cleaned.replace(".", "/")
        for prefix in ("", "src/"):
            for suffix in (".py", "/__init__.py", ".ts", ".tsx", ".js", ".swift", ".go", ".rs"):
                cand = f"{prefix}{rel}{suffix}"
                if cand in known:
                    hits.append(cand)
    return hits


def build_symbol_graph(
    root: str | Path,
    *,
    max_files: int = 500,
    max_bytes: int = 32 * 1024 * 1024,
) -> dict:
    """Build an in-memory symbol & local import graph from tracked working files."""
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--cached", "-z"],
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
    symbols_by_file: dict[str, list[str]] = {}
    files_by_symbol: dict[str, list[str]] = {}
    imports: dict[str, set[str]] = {p: set() for p in tracked}
    imported_by: dict[str, set[str]] = {p: set() for p in tracked}

    remaining = max(0, min(int(max_bytes), 64 * 1024 * 1024))
    for name in tracked:
        path = Path(name)
        try:
            data = _read(root, path, min(MAX_FILE, remaining))
            if data is None or len(data) > remaining or b"\x00" in data:
                continue
            remaining -= len(data)
            text = data.decode()
        except (OSError, UnicodeError):
            continue

        decls = list(dict.fromkeys(DECL.findall(text)))[:120]
        symbols_by_file[name] = decls
        for sym in decls:
            files_by_symbol.setdefault(sym.casefold(), []).append(name)

        targets: set[str] = set()
        if path.suffix.lower() in {".py", ".pyi"}:
            for from_mod, imp_list in PY_IMPORT_RE.findall(text):
                if from_mod:
                    targets.update(_module_to_candidates(path, from_mod, known))
                if imp_list:
                    for part in imp_list.split(","):
                        mod = part.strip().split(" as ")[0].strip()
                        targets.update(_module_to_candidates(path, mod, known))
        elif path.suffix.lower() in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
            for mod in JS_IMPORT_RE.findall(text):
                targets.update(_module_to_candidates(path, mod, known))

        targets.discard(name)
        imports[name] = targets
        for tgt in targets:
            imported_by.setdefault(tgt, set()).add(name)

    return {
        "files_indexed": len(symbols_by_file),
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
) -> dict:
    """Return coupled neighbor files (imports + reverse importers + symbol definitions)."""
    graph = build_symbol_graph(root)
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
        "anchors": anchors,
        "related_paths": related[: max(0, min(int(limit), 25))],
        "matched_symbols": matched_symbols,
    }
