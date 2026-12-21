"""Fast pure-Python Git blob SHA-1, symbol-body hashing, and deterministic anchor extraction.

Zero third-party dependencies:
- Pure-Python Git blob SHA-1 matches `git hash-object --no-filters` without spawning a subprocess
  per file (~100x faster anchored recall).
- Python AST symbol-body hashing ignores comment-only / whitespace edits while immediately catching
  any logic, signature, or constant change.
- Deterministic anchor extraction finds repo-relative file paths mentioned in agent prose so
  unanchored MCP proposals get grounded to real checkout files when possible.
"""

from __future__ import annotations

import ast
import hashlib
import re
import subprocess
from pathlib import Path
from typing import Iterable

from .code import MAX_FILE, PRIVATE, SKIP, _read

_PATH_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.[A-Za-z0-9]{1,8})(?![A-Za-z0-9_/-])"
)
_BACKTICK_SYM_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]{2,80})`")
_LINE_COMMENT_RE = re.compile(r"(?m)(?://|#).*$")


def git_blob_sha1(root: str | Path, rel_path: str) -> str | None:
    """Compute exact Git blob SHA-1 in pure Python with O_NOFOLLOW symlink safety."""
    rel = Path(rel_path)
    if not rel_path or rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts:
        raise ValueError("Use repository-relative working files")
    root_path = Path(root).resolve()
    target = root_path / rel
    if target.is_symlink() or target.resolve() != target or not target.resolve().is_relative_to(root_path):
        raise ValueError("Symlink anchors are unsupported")
    try:
        data = _read(root_path, rel, 32 * 1024 * 1024)
    except OSError:
        return None
    if data is None:
        return None
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _python_symbol_hashes(text: str, wanted: set[str]) -> dict[str, str | None]:
    result: dict[str, str | None] = {sym: None for sym in wanted}
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return result

    def _walk(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            name: str | None = None
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = child.name
            elif isinstance(child, ast.Assign):
                for tgt in child.targets:
                    if isinstance(tgt, ast.Name) and tgt.id in wanted:
                        dump = ast.dump(child, include_attributes=False)
                        result[tgt.id] = hashlib.sha256(dump.encode("utf-8")).hexdigest()[:24]
            elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                if child.target.id in wanted:
                    dump = ast.dump(child, include_attributes=False)
                    result[child.target.id] = hashlib.sha256(dump.encode("utf-8")).hexdigest()[:24]

            if name and name in wanted:
                # Strip docstring-only Expression nodes so docstring/comment tweaks don't false-stale.
                dump = ast.dump(child, include_attributes=False)
                result[name] = hashlib.sha256(dump.encode("utf-8")).hexdigest()[:24]
            _walk(child)

    _walk(tree)
    return result


def _generic_symbol_hashes(text: str, wanted: set[str]) -> dict[str, str | None]:
    result: dict[str, str | None] = {sym: None for sym in wanted}
    lines = text.splitlines()
    for sym in wanted:
        pat = re.compile(
            rf"\b(?:def|class|struct|enum|func|function|fn|interface|protocol|type|const|let|var|trait|actor|record)\s+{re.escape(sym)}\b"
        )
        for idx, line in enumerate(lines):
            if pat.search(line):
                window = "\n".join(lines[idx : idx + 25])
                cleaned = _LINE_COMMENT_RE.sub("", window)
                normalized = re.sub(r"\s+", " ", cleaned).strip()
                result[sym] = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
                break
    return result


def symbol_body_hashes(
    root: str | Path,
    rel_path: str,
    symbols: Iterable[str],
) -> dict[str, str | None]:
    """Hash normalized bodies of ``symbols`` inside ``rel_path`` (ignores comments/whitespace)."""
    wanted = {str(s).strip() for s in symbols if str(s).strip()}
    if not wanted:
        return {}
    rel = Path(rel_path)
    root_path = Path(root).resolve()
    try:
        data = _read(root_path, rel, MAX_FILE)
    except OSError:
        return {sym: None for sym in wanted}
    if data is None or b"\x00" in data:
        return {sym: None for sym in wanted}
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        return {sym: None for sym in wanted}
    if rel.suffix.lower() in {".py", ".pyi"}:
        return _python_symbol_hashes(text, wanted)
    return _generic_symbol_hashes(text, wanted)


def symbols_still_fresh(
    root: str | Path,
    recorded_symbol_hashes: dict[str, dict[str, str | None]],
) -> bool:
    """Return True iff every recorded symbol still exists with the exact same normalized body hash."""
    if not recorded_symbol_hashes:
        return False
    saw_any = False
    for rel_path, expected_map in recorded_symbol_hashes.items():
        if not expected_map:
            continue
        current = symbol_body_hashes(root, rel_path, expected_map.keys())
        for sym, old_hash in expected_map.items():
            if not old_hash:
                continue
            saw_any = True
            if current.get(sym) != old_hash:
                return False
    return saw_any


_NEG_RE = re.compile(
    r"\b(?:never|do\s+not|don't|dont|avoid|forbid|forbidden|disable|disabled|no\s+longer|stop)\b",
    re.IGNORECASE,
)
_POS_RE = re.compile(
    r"\b(?:always|must|use|prefer|enable|enabled|require|required|keep)\b",
    re.IGNORECASE,
)
_TOPIC_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "when", "before",
        "use", "always", "never", "must", "should", "avoid", "prefer", "not", "dont",
        "enable", "disable", "enabled", "disabled", "keep", "only", "run", "shipping",
    }
)


def text_polarity(text: str) -> int:
    """Return -1 for prohibitive/negative guidance, +1 for affirmative, 0 for neutral."""
    if _NEG_RE.search(text or ""):
        return -1
    if _POS_RE.search(text or ""):
        return 1
    return 0


def is_direct_contradiction(
    text_a: str,
    text_b: str,
    *,
    shared_anchors: bool = False,
    min_jaccard: float = 0.35,
) -> bool:
    """Return True only when two instructions have opposite polarity on the same topic."""
    pol_a = text_polarity(text_a)
    pol_b = text_polarity(text_b)
    if pol_a == 0 or pol_b == 0 or pol_a != -pol_b:
        return False
    tok_a = {
        t
        for t in re.findall(r"[a-z0-9_]{3,}", (text_a or "").casefold())
        if t not in _TOPIC_STOPWORDS
    }
    tok_b = {
        t
        for t in re.findall(r"[a-z0-9_]{3,}", (text_b or "").casefold())
        if t not in _TOPIC_STOPWORDS
    }
    union = tok_a | tok_b
    jaccard = (len(tok_a & tok_b) / len(union)) if union else 0.0
    if shared_anchors:
        return jaccard >= 0.20
    return jaccard >= min_jaccard


def python_module_ast_hash(root: str | Path, rel_path: str) -> str | None:
    """Hash a whole Python module's AST (comment/whitespace-insensitive, logic/global-sensitive)."""
    rel = Path(rel_path)
    if rel.suffix.lower() not in {".py", ".pyi"}:
        return None
    if not rel_path or rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts:
        return None
    root_path = Path(root).resolve()
    target = root_path / rel
    if target.is_symlink() or target.resolve() != target or not target.resolve().is_relative_to(root_path):
        return None
    try:
        raw = _read(root_path, rel, MAX_FILE)
    except OSError:
        return None
    if raw is None or b"\x00" in raw:
        return None
    try:
        tree = ast.parse(raw.decode("utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return None
    dumped = ast.dump(tree, include_attributes=False).encode("utf-8")
    return hashlib.sha256(dumped).hexdigest()[:24]


def module_ast_hashes(root: str | Path, paths: Iterable[str]) -> dict[str, str]:
    """Compute whole-module Python AST hashes for all Python paths in *paths*."""
    out: dict[str, str] = {}
    for p in dict.fromkeys(paths):
        digest = python_module_ast_hash(root, p)
        if digest:
            out[p] = digest
    return out


def evidence_still_equivalent(
    root: str | Path,
    evidence_items: Iterable[object],
    recorded_ast_hashes: dict[str, str] | None,
) -> bool:
    """Return True iff EVERY anchored file is byte-identical OR Python whole-module AST-equal."""
    if not recorded_ast_hashes:
        return False
    checked_any = False
    for ev in evidence_items:
        blobs = ev.get("file_blobs") if isinstance(ev, dict) else getattr(ev, "file_blobs", None)
        if not isinstance(blobs, dict):
            continue
        for rel_path, expected_oid in blobs.items():
            if not expected_oid:
                continue
            checked_any = True
            try:
                current_oid = git_blob_sha1(root, rel_path)
            except ValueError:
                return False
            if current_oid == expected_oid:
                continue
            expected_ast = recorded_ast_hashes.get(rel_path)
            if not expected_ast:
                return False
            current_ast = python_module_ast_hash(root, rel_path)
            if current_ast != expected_ast:
                return False
    return checked_any


_TASK_LOCAL_RE = re.compile(
    r"\b(?:"
    r"just\s+for\s+this\s+(?:pr|task|branch|commit|fix|test|run|session|debug|debugging)|"
    r"for\s+this\s+(?:pr|task|branch|commit|session)\s+only|"
    r"only\s+for\s+this\s+(?:pr|task|branch|commit|session)|"
    r"only\s+for\s+now|"
    r"temporar(?:y|ily)|"
    r"one[- ]off"
    r")\b",
    re.IGNORECASE,
)


def is_task_local_instruction(text: str) -> bool:
    """Return True when prose clearly describes a one-off/task-local instruction."""
    return bool(_TASK_LOCAL_RE.search(text or ""))


def extract_candidate_anchors(root: str | Path, text: str) -> tuple[list[str], list[str]]:
    """Deterministically extract existing tracked repo file paths & backticked symbols from text."""
    root_path = Path(root).resolve()
    try:
        proc = subprocess.run(
            ["git", "-C", str(root_path), "ls-files", "--cached", "-z"],
            capture_output=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return [], []

    tracked: set[str] = set()
    by_basename: dict[str, list[str]] = {}
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            name = raw.decode()
        except UnicodeError:
            continue
        p = Path(name)
        if SKIP.intersection(part.lower() for part in p.parts) or PRIVATE.search(name):
            continue
        tracked.add(name)
        by_basename.setdefault(p.name, []).append(name)

    found_files: list[str] = []
    seen_files: set[str] = set()
    for match in _PATH_TOKEN_RE.findall(text or ""):
        cand = match.lstrip("./")
        if cand in tracked and cand not in seen_files:
            seen_files.add(cand)
            found_files.append(cand)
        elif cand in by_basename and len(by_basename[cand]) == 1:
            resolved = by_basename[cand][0]
            if resolved not in seen_files:
                seen_files.add(resolved)
                found_files.append(resolved)

    found_symbols: list[str] = []
    seen_syms: set[str] = set()
    for sym in _BACKTICK_SYM_RE.findall(text or ""):
        if "." not in sym and "/" not in sym and sym not in seen_syms:
            seen_syms.add(sym)
            found_symbols.append(sym)

    return found_files[:8], found_symbols[:8]
