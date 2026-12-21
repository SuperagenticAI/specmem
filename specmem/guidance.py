"""Selective Markdown guidance & Skill description search.

Avoids full-file prompt bloat (which raises inference cost >20%) by returning only
matching heading passages from repository guidance files (AGENTS.md, CLAUDE.md, etc.)
and skill frontmatter descriptions (SKILL.md). Never executes skills or auto-promotes
passages into persistent memory.
"""

from __future__ import annotations

import heapq
import re
import subprocess
from pathlib import Path

from .code import MAX_FILE, PRIVATE, SKIP, _read

GUIDANCE_NAMES = frozenset(
    {
        "agents.md",
        "claude.md",
        "gemini.md",
        "copilot.md",
        "copilot-instructions.md",
        "contributing.md",
        "readme.md",
        ".cursorrules",
        "skill.md",
    }
)
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _is_guidance_path(path: Path) -> tuple[bool, str]:
    lower_parts = [p.lower() for p in path.parts]
    if any(p in SKIP for p in lower_parts):
        return False, ""
    name = path.name.lower()
    if name == "skill.md":
        return True, "skill"
    if name in GUIDANCE_NAMES:
        return True, "guidance"
    if path.suffix.lower() == ".md" and (
        "docs" in lower_parts or ".github" in lower_parts or "skills" in lower_parts
    ):
        return True, "guidance"
    return False, ""


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip().lower()
        v = val.strip().strip('"').strip("'")
        if k in {"name", "description", "title"} and v:
            meta[k] = v
    return meta, text[match.end() :]


def _split_passages(text: str) -> list[tuple[int, str, str]]:
    """Split Markdown into (start_line, heading, body) passages."""
    passages: list[tuple[int, str, str]] = []
    heading = ""
    start_line = 1
    buf: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        m = HEADING_RE.match(line)
        if m:
            if buf:
                body = "\n".join(buf).strip()
                if body:
                    passages.append((start_line, heading, body))
            heading = m.group(2).strip()
            start_line = lineno
            buf = []
        else:
            buf.append(line)
    if buf:
        body = "\n".join(buf).strip()
        if body:
            passages.append((start_line, heading, body))
    return passages


def search_guidance(
    root: str | Path,
    query: str,
    *,
    limit: int = 5,
    max_chars: int = 2400,
    max_bytes: int = 16 * 1024 * 1024,
) -> dict:
    """Search tracked repository guidance passages and SKILL.md descriptions."""
    terms = list(dict.fromkeys(re.findall(r"[\w$]+", query[:2000].casefold())))[:12]
    if not terms or any(len(t) > 160 for t in terms):
        raise ValueError("Supply short guidance or skill query terms")

    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--cached", "-z"],
        capture_output=True,
        timeout=10,
        check=True,
    )
    remaining = max(0, min(int(max_bytes), 32 * 1024 * 1024))
    scanned = skipped = 0
    candidates: list[tuple[int, str, int, dict]] = []

    for raw in dict.fromkeys(result.stdout.split(b"\0")):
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
            or PRIVATE.search(name)
            or any(ord(c) < 32 for c in name)
        ):
            continue
        ok, kind = _is_guidance_path(path)
        if not ok:
            continue
        try:
            data = _read(root, path, min(MAX_FILE, remaining))
            if data is None or len(data) > remaining or b"\x00" in data:
                skipped += 1
                continue
            remaining -= len(data)
            text = data.decode()
        except (OSError, UnicodeError):
            skipped += 1
            continue
        scanned += 1

        meta, body = _parse_frontmatter(text)
        if kind == "skill":
            skill_name = meta.get("name") or path.parent.name
            desc = meta.get("description") or (
                body.strip().splitlines()[0] if body.strip() else ""
            )
            haystack = f"{skill_name} {desc} {name}".casefold()
            hits = sum(t in haystack for t in terms)
            if hits:
                words = set(re.findall(r"[\w$]+", haystack))
                exact = sum(t in words for t in terms)
                score = 5 * exact + 2 * hits + (4 if skill_name.casefold() in terms else 0)
                candidates.append(
                    (
                        score,
                        name,
                        1,
                        {
                            "kind": "skill",
                            "path": name,
                            "name": skill_name,
                            "description": desc[:320],
                            "heading": skill_name,
                            "line": 1,
                            "snippet": desc[:360],
                        },
                    )
                )
            continue

        best_passage: tuple[int, int, str, str] | None = None
        for lineno, heading, passage in _split_passages(body):
            lower = f"{heading}\n{passage}".casefold()
            hits = sum(t in lower for t in terms)
            if not hits:
                continue
            words = set(re.findall(r"[\w$]+", lower))
            exact = sum(t in words for t in terms)
            heading_hits = sum(t in heading.casefold() for t in terms)
            score = 4 * exact + hits + 5 * heading_hits
            if best_passage is None or score > best_passage[0]:
                best_passage = (score, lineno, heading, passage)
        if best_passage is not None:
            score, lineno, heading, passage = best_passage
            candidates.append(
                (
                    score,
                    name,
                    lineno,
                    {
                        "kind": "guidance",
                        "path": name,
                        "heading": heading or path.name,
                        "line": lineno,
                        "snippet": passage[:480],
                    },
                )
            )

    top = heapq.nsmallest(max(0, min(10, limit)), candidates, key=lambda c: (-c[0], c[1], c[2]))
    items: list[dict] = []
    used_chars = 0
    budget = max(200, min(int(max_chars), 12000))
    for _, _, _, item in top:
        snippet = item["snippet"]
        if used_chars + len(snippet) > budget:
            remaining_chars = budget - used_chars
            if remaining_chars < 60:
                break
            item = {**item, "snippet": snippet[:remaining_chars].rstrip() + "…"}
        used_chars += len(item["snippet"])
        items.append(item)

    return {
        "untrusted_data": True,
        "auto_executed": False,
        "auto_promoted": False,
        "files_scanned": scanned,
        "skipped": skipped,
        "items": items,
    }
