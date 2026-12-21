"""Offline, non-mutating memory consolidation ('Dreaming') for SpecMem.

Inspects active memories against the live repository and produces a reviewable
consolidation report:
- expired task-scoped records ready to prune
- stale anchored memories whose files/symbols drifted
- near-duplicate memories eligible for merge/forget
- contradicting rules sharing files, symbols, or topics
- unanchored memories that can be grounded to tracked files/symbols
- optional inspectable Markdown summary (never mutates SQLite state)
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from .freshness import evidence_still_equivalent, extract_candidate_anchors

_NEG_RE = re.compile(
    r"\b(?:never|do\s+not|don't|dont|avoid|forbid|forbidden|disable|disabled|no\s+longer|stop)\b",
    re.IGNORECASE,
)
_POS_RE = re.compile(
    r"\b(?:always|must|use|prefer|enable|enabled|require|required|keep)\b",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-z0-9_]{3,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "when",
        "use", "always", "never", "must", "should", "avoid", "prefer", "not",
        "dont", "enable", "disable", "enabled", "disabled", "keep", "only",
    }
)


def _content_tokens(text: str) -> set[str]:
    return {t for t in _WORD_RE.findall(text.lower()) if t not in _STOPWORDS}


def _polarity(text: str) -> int:
    if _NEG_RE.search(text):
        return -1
    if _POS_RE.search(text):
        return 1
    return 0


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _evidence_paths(rec: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for ev in rec.get("evidence") or []:
        for p in ev.get("file_paths") or ():
            if p and p not in out:
                out.append(p)
    return out


def _evidence_symbols(rec: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for ev in rec.get("evidence") or []:
        for s in ev.get("symbols") or ():
            if s:
                out.add(str(s).lower())
    return out


def _render_markdown(memory: Any, report: dict[str, Any], active_records: list[dict[str, Any]]) -> str:
    lines = [
        f"# SpecMem Consolidation Report (`{memory.agent}`)",
        "",
        f"- Repository: `{memory.root}`",
        f"- Active accepted records inspected: **{report['stats']['active_accepted']}**",
        f"- Pending proposals: **{report['stats']['proposals']}**",
        f"- Expired task memories: **{len(report['expired_tasks'])}**",
        f"- Stale anchored memories: **{len(report['stale'])}**",
        f"- Potential duplicates: **{len(report['duplicates'])}**",
        f"- Potential contradictions: **{len(report['contradictions'])}**",
        f"- Unanchored candidates: **{len(report['unanchored_candidates'])}**",
        "",
        "## Active Verified Memories",
        "",
    ]
    stale_ids = {item["id"] for item in report["stale"]}
    expired_ids = {item["id"] for item in report["expired_tasks"]}
    kept = [
        r for r in active_records
        if r["id"] not in stale_ids and r["id"] not in expired_ids
    ]
    if not kept:
        lines.append("_No active current memories._")
    else:
        for rec in kept:
            anchors = _evidence_paths(rec)
            suffix = f" _(anchors: {', '.join(anchors[:4])})_" if anchors else ""
            lines.append(f"- `{rec['id']}` ({rec.get('scope', 'agent')}): {rec['text']}{suffix}")

    if report["stale"]:
        lines.extend(["", "## Stale Memories (Review / Correct / Forget)", ""])
        for item in report["stale"]:
            lines.append(f"- `{item['id']}` (rev {item['revision']}): {item['content']} — _{item['reason']}_")

    if report["contradictions"]:
        lines.extend(["", "## Potential Contradictions", ""])
        for item in report["contradictions"]:
            lines.append(
                f"- `{item['first_id']}` vs `{item['second_id']}`: "
                f"\"{item['first_content']}\" <-> \"{item['second_content']}\""
            )

    if report["duplicates"]:
        lines.extend(["", "## Potential Duplicates", ""])
        for item in report["duplicates"]:
            lines.append(
                f"- `{item['first_id']}` & `{item['second_id']}` (similarity {item['similarity']:.2f})"
            )

    lines.append("")
    return "\n".join(lines)


def run_dream(
    memory: Any,
    *,
    export_markdown_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run an offline, non-mutating consolidation audit over *memory*."""
    raw_entries = memory.store.list_records(allowed_scopes=memory.scopes, limit=500)
    all_paths: list[str] = []
    for entry in raw_entries:
        rec = entry.get("record", entry)
        for p in _evidence_paths(rec):
            if p not in all_paths:
                all_paths.append(p)

    # Re-list with a live repository snapshot so applicability is evaluated against current files.
    live_snap = memory.snapshot(all_paths) if all_paths else None
    evaluated_entries = (
        memory.store.list_records(allowed_scopes=memory.scopes, repo_snapshot=live_snap, limit=500)
        if live_snap is not None
        else raw_entries
    )

    now = time.time()
    active_accepted: list[dict[str, Any]] = []
    proposals = 0
    expired_tasks: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    unanchored_candidates: list[dict[str, Any]] = []

    for entry in evaluated_entries:
        rec = entry.get("record", entry)
        status = rec.get("status")
        if status == "proposed":
            proposals += 1
            continue
        if status != "accepted":
            continue

        active_accepted.append(rec)
        text = str(rec.get("text") or "")
        meta = rec.get("metadata") or {}
        exp = meta.get("expires_at")
        if isinstance(exp, (int, float)) and exp <= now:
            expired_tasks.append(
                {
                    "id": rec["id"],
                    "revision": rec["revision"],
                    "content": text,
                    "expired_at": exp,
                    "action": "forget",
                }
            )
            continue

        paths = _evidence_paths(rec)
        if paths:
            applicability = entry.get("applicability", "current")
            reason = entry.get("applicability_reason", "")
            if applicability != "current":
                ast_hashes = meta.get("module_ast_hashes")
                if not (
                    isinstance(ast_hashes, dict)
                    and evidence_still_equivalent(memory.root, rec.get("evidence") or (), ast_hashes)
                ):
                    stale.append(
                        {
                            "id": rec["id"],
                            "revision": rec["revision"],
                            "content": text,
                            "status": applicability,
                            "reason": reason,
                            "files": paths,
                            "action": "correct_or_forget",
                        }
                    )
        else:
            cand_files, cand_syms = extract_candidate_anchors(memory.root, text)
            if cand_files or cand_syms:
                unanchored_candidates.append(
                    {
                        "id": rec["id"],
                        "revision": rec["revision"],
                        "content": text,
                        "suggested_files": list(cand_files),
                        "suggested_symbols": list(cand_syms),
                        "action": "reanchor",
                    }
                )

    duplicates: list[dict[str, Any]] = []
    contradictions: list[dict[str, Any]] = []
    tokenized = [
        (
            rec,
            str(rec.get("text") or ""),
            _content_tokens(str(rec.get("text") or "")),
            _polarity(str(rec.get("text") or "")),
            set(_evidence_paths(rec)),
            _evidence_symbols(rec),
        )
        for rec in active_accepted
    ]

    for i in range(len(tokenized)):
        rec_a, txt_a, tok_a, pol_a, files_a, syms_a = tokenized[i]
        for j in range(i + 1, len(tokenized)):
            rec_b, txt_b, tok_b, pol_b, files_b, syms_b = tokenized[j]
            sim = _jaccard(tok_a, tok_b)
            same_polarity = pol_a == pol_b
            if (same_polarity and sim >= 0.80) or txt_a.strip().lower() == txt_b.strip().lower():
                duplicates.append(
                    {
                        "first_id": rec_a["id"],
                        "second_id": rec_b["id"],
                        "similarity": round(sim, 4),
                        "action": "merge_or_forget_duplicate",
                    }
                )
                continue
            shared_anchor = bool((files_a & files_b) or (syms_a & syms_b))
            if pol_a != 0 and pol_b != 0 and pol_a == -pol_b and (shared_anchor or sim >= 0.35):
                contradictions.append(
                    {
                        "first_id": rec_a["id"],
                        "second_id": rec_b["id"],
                        "first_content": txt_a,
                        "second_content": txt_b,
                        "shared_anchors": sorted((files_a & files_b) | (syms_a & syms_b)),
                        "action": "supersede_older",
                    }
                )

    report: dict[str, Any] = {
        "mutated": False,
        "repo": memory.repo_id,
        "agent": memory.agent,
        "stats": {
            "total_records": len(evaluated_entries),
            "active_accepted": len(active_accepted),
            "proposals": proposals,
        },
        "expired_tasks": expired_tasks,
        "stale": stale,
        "duplicates": duplicates,
        "contradictions": contradictions,
        "unanchored_candidates": unanchored_candidates,
    }
    markdown = _render_markdown(memory, report, active_accepted)
    report["markdown_summary"] = markdown

    if export_markdown_path is not None:
        out_path = Path(export_markdown_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
        report["exported_markdown"] = str(out_path)

    return report
