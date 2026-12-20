"""JSON commands for repository owners and local agent wrappers."""

import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from . import RepositoryMemory, __version__
from .imports import portable


def parser():
    p = argparse.ArgumentParser(prog="specmem", description="Git-aware memory for coding agents")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--repo", default=".", help="Git working tree")
    p.add_argument("--agent", required=True, help="Persistent agent identity across sessions")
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
    commands.add_parser("index").add_argument("--force", action="store_true")
    code = commands.add_parser("code")
    code.add_argument("query")
    code.add_argument("--limit", type=int, default=5)
    recall = commands.add_parser("recall")
    recall.add_argument("query", nargs="?", default="")
    recall.add_argument("--tokens", type=int, default=600)
    recall.add_argument("--limit", type=int, default=5)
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
        return memory.context(args.query, max_tokens=args.tokens, limit=args.limit)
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
