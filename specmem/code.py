"""Bounded live search. No persistent source index and no model calls."""

import heapq
import os
import re
import stat
import subprocess
from pathlib import Path

SOURCE = set(
    "py pyi swift js jsx ts tsx mjs cjs go rs rb c cc cpp h hpp m mm java kt scala cs php lua sh sql vue svelte dart ex exs zig".split()
)
SKIP = {
    ".git",
    "node_modules",
    "vendor",
    "build",
    "dist",
    "deriveddata",
    ".venv",
    "target",
    "pods",
    "generated",
}
PRIVATE = re.compile(
    r"(^|[./_-])(secrets?|credentials?|private[_-]?key|id_rsa|env)([./_-]|$)", re.I
)
DECL = re.compile(
    r"\b(?:def|class|struct|enum|func|function|fn|interface|protocol|type|const|let|var|trait|actor|record)\s+([$\w]+)"
)
MAX_FILE = 512 * 1024


def _read(root, path, cap):
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
    try:
        for part in path.parts[:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(
            os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb"
        ) as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > cap:
                return None
            return file.read(cap + 1)
    finally:
        os.close(fd)


def _candidate_files_via_git_grep(root, terms):
    """Use native C `git grep -l -I -i -F` to shortlist matching tracked files at high speed."""
    cmd = ["git", "-C", str(root), "grep", "-l", "-I", "-i", "-F", "-z"]
    for t in terms:
        cmd.extend(["-e", t])
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 1:
        return []
    if proc.returncode != 0:
        return None
    return [raw for raw in dict.fromkeys(proc.stdout.split(b"\0")) if raw]


def search_code(root, query, *, limit=5, max_bytes=64 * 1024 * 1024):
    """Search tracked working files. Uses native git grep shortlist with safe Python ranking."""
    terms = list(dict.fromkeys(re.findall(r"[\w$]+", query[:2000].casefold())))[:12]
    if not terms or any(len(t) > 160 for t in terms):
        raise ValueError("Supply a short identifier, filename or code terms")

    shortlist = _candidate_files_via_git_grep(root, terms)
    if shortlist is None:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--cached", "-z"],
            capture_output=True,
            timeout=10,
            check=True,
        )
        raw_paths = list(dict.fromkeys(result.stdout.split(b"\0")))
    else:
        raw_paths = shortlist

    remaining = max(0, min(int(max_bytes), 64 * 1024 * 1024))
    scanned = skipped = 0
    matches = []
    for raw in raw_paths:
        if not raw:
            continue
        try:
            name = raw.decode()
        except UnicodeError:
            skipped += 1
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
        try:
            data = _read(root, path, min(MAX_FILE, remaining))
            if data is None or len(data) > remaining:
                skipped += 1
                continue
            remaining -= len(data)
            if b"\x00" in data:
                skipped += 1
                continue
            text = data.decode()
        except (OSError, UnicodeError):
            skipped += 1
            continue
        scanned += 1
        folded = text.casefold()
        if not any(t in folded for t in terms):
            continue
        best = None
        for n, line in enumerate(text.splitlines(), 1):
            if len(line) > 1500:
                continue
            lower = line.casefold()
            count = sum(t in lower for t in terms)
            if not count:
                continue
            words = set(re.findall(r"[\w$]+", lower))
            exact = sum(t in words for t in terms)
            declaration = any(s in terms for s in DECL.findall(lower))
            score = 4 * exact + count + 8 * declaration + sum(t in name.casefold() for t in terms)
            if best is None or score > best[0]:
                start = max(0, min(lower.find(t) for t in terms if t in lower) - 80)
                best = (score, name, n, line[start : start + 240], declaration)
        if best:
            matches.append(best)
    top = heapq.nsmallest(max(0, min(10, limit)), matches, key=lambda m: (-m[0], m[1]))
    return dict(
        untrusted_data=True,
        files_scanned=scanned,
        skipped=skipped,
        items=[dict(path=p, line=n, snippet=s, definition_hint=d) for _, p, n, s, d in top],
    )
