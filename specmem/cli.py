"""JSON commands for repository owners and local agent wrappers."""

import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from . import RepositoryMemory, __version__
from .dream import run_dream
from .hooks import SUPPORTED_HARNESSES, install_hooks
from .imports import portable


def parser():
    p = argparse.ArgumentParser(prog="specmem", description="Git-aware memory for coding agents")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--repo", default=".", help="Git working tree")
    p.add_argument("--agent", default="default", help="Persistent agent identity across sessions")
    from .backends import BACKENDS

    p.add_argument("--model", help="Local Sentence Transformers folder")
    p.add_argument("--backend", choices=BACKENDS, default="flat")
    commands = p.add_subparsers(dest="command", required=True)
    for command in ("status", "export", "list"):
        commands.add_parser(command)

    for command in ("remember", "propose"):
        sub = commands.add_parser(command)
        sub.add_argument("text")
        sub.add_argument("--file", action="append", default=[])
        sub.add_argument("--symbol", action="append", default=[])
        sub.add_argument("--session", default="")
        sub.add_argument("--source", default="", help="Stable event ID for replay")
        sub.add_argument("--pin", action="store_true")
        sub.add_argument("--scope", choices=("agent", "task"), default="agent")
        sub.add_argument("--ttl", type=int, default=None, help="TTL in seconds for task scope")
        sub.add_argument("--supersedes", default="", help="Explicit record ID to supersede")
        sub.add_argument(
            "--supersede-conflicts",
            action="store_true",
            help="Automatically supersede overlapping contradictory memories",
        )
        sub.add_argument(
            "--auto-anchor",
            action="store_true",
            help="Extract tracked file/symbol anchors from text when omitted",
        )

    commands.add_parser("index").add_argument("--force", action="store_true")

    code = commands.add_parser("code")
    code.add_argument("query")
    code.add_argument("--limit", type=int, default=5)

    guidance = commands.add_parser("guidance")
    guidance.add_argument("query", nargs="?", default="")
    guidance.add_argument("--limit", type=int, default=5)

    graph = commands.add_parser("graph")
    graph.add_argument("--path", action="append", default=[])
    graph.add_argument("--symbol", action="append", default=[])
    graph.add_argument("--depth", type=int, default=1)
    graph.add_argument("--limit", type=int, default=10)

    recall = commands.add_parser("recall")
    recall.add_argument("query", nargs="?", default="")
    recall.add_argument("--tokens", type=int, default=600)
    recall.add_argument("--limit", type=int, default=5)
    recall.add_argument("--path", action="append", default=[])
    recall.add_argument("--symbol", action="append", default=[])
    recall.add_argument("--expand-graph", action="store_true")

    dream = commands.add_parser("dream")
    dream.add_argument("--export-md", type=Path, default=None, help="Optional Markdown output path")

    hooks = commands.add_parser("install-hooks")
    hooks.add_argument(
        "--harness",
        action="append",
        choices=(*SUPPORTED_HARNESSES, "all"),
        default=[],
        help="Target harness (repeatable, or 'all')",
    )
    hooks.add_argument("--apply", action="store_true", help="Write files instead of dry-run")

    log_ev = commands.add_parser("log-event")
    log_ev.add_argument("text")
    log_ev.add_argument("--kind", default="note")
    log_ev.add_argument("--session", default="")
    log_ev.add_argument("--file", action="append", default=[])
    log_ev.add_argument("--ttl", type=int, default=None)

    search_ev = commands.add_parser("search-events")
    search_ev.add_argument("query")
    search_ev.add_argument("--kind", default="")
    search_ev.add_argument("--limit", type=int, default=5)

    for command in ("correct", "forget", "accept"):
        sub = commands.add_parser(command)
        sub.add_argument("id")
        if command != "accept":
            sub.add_argument("--revision", type=int, required=True)
        if command == "correct":
            sub.add_argument("text")

    importer = commands.add_parser("import")
    importer.add_argument("file", type=Path)
    importer.add_argument("--apply", action="store_true", help="Stage as proposals for review")
    return p


def execute(memory, args):
    store = memory.store
    command = args.command
    if command == "code":
        return memory.search_code(args.query, limit=args.limit)
    if command == "guidance":
        return memory.search_guidance(args.query, limit=args.limit)
    if command == "graph":
        return memory.related_files(
            paths=args.path,
            symbols=args.symbol,
            depth=args.depth,
            limit=args.limit,
        )
    if command == "dream":
        return run_dream(memory, export_markdown_path=args.export_md)
    if command == "install-hooks":
        return install_hooks(
            memory.root,
            args.harness or ["all"],
            agent=memory.agent,
            dry_run=not args.apply,
        )
    if command == "log-event":
        return memory.log_event(
            args.text,
            kind=args.kind,
            session_id=args.session,
            ttl_seconds=args.ttl,
        )
    if command == "search-events":
        return memory.search_events(
            args.query,
            limit=args.limit,
        )
    if command == "index":
        try:
            return memory.index_vectors(force=args.force)
        except Exception as exc:
            raise ValueError(
                f"Index unavailable. Check model and optional drivers ({type(exc).__name__})"
            ) from exc
    if command == "status":
        return dict(
            store.capabilities(),
            repo=memory.repo_id,
            agent=memory.agent,
            count=store.count_records(allowed_scopes=memory.scopes),
        )
    if command == "recall":
        return memory.context(
            args.query,
            max_tokens=args.tokens,
            limit=args.limit,
            paths=args.path,
            symbols=args.symbol,
            expand_graph=args.expand_graph,
        )
    if command in ("remember", "propose"):
        record = memory.remember(
            args.text,
            files=args.file,
            symbols=args.symbol,
            session=args.session,
            source=args.source,
            propose=command == "propose",
            pinned=args.pin,
            provider="cli" if command == "propose" else "user",
            scope=args.scope,
            ttl_seconds=args.ttl,
            supersedes=args.supersedes or None,
            supersede_conflicts=args.supersede_conflicts,
            auto_anchor=args.auto_anchor,
        )
        return record.to_dict() if record else {"status": "suppressed"}
    if command == "accept":
        return store.accept_proposal(args.id, allowed_scopes=memory.scopes).to_dict()
    if command == "correct":
        return memory.correct(args.id, args.revision, args.text).to_dict()
    if command == "forget":
        return memory.forget(args.id, args.revision).to_dict()
    if command == "export":
        return store.export_portable(allowed_scopes=memory.scopes)
    if command == "list":
        return store.list_records(allowed_scopes=memory.scopes)
    if command == "import":
        bundle = json.loads(args.file.read_text(encoding="utf-8"))
        return store.import_portable(
            portable(bundle),
            target_scope="agent",
            target_owner=memory.agent,
            dry_run=not args.apply,
        )
    raise ValueError("Unknown command")


def main():
    args = parser().parse_args()
    try:
        from .vectors import local_model

        config = (
            local_model(args.model, args.backend)
            if args.model and args.command in ("index", "recall")
            else None
        )
        with RepositoryMemory(args.repo, args.agent, vectors=config) as memory:
            result = execute(memory, args)
        print(json.dumps(result, ensure_ascii=False))
        return int(args.command == "forget" and not result["forgotten"])
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
