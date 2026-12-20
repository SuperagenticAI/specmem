"""Tests for selective Markdown guidance, SKILL.md discovery, and symbol/import graph recall."""

from __future__ import annotations

import subprocess
from pathlib import Path

from specmem import RepositoryMemory, build_symbol_graph, related_files, search_guidance
from specmem.mcp import handle as mcp_handle


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    return repo


def test_selective_guidance_returns_matching_passage_and_skill_description_without_bloat(
    tmp_path: Path,
):
    repo = _init_repo(tmp_path)
    (repo / "AGENTS.md").write_text(
        "# Repository Guide\n\n"
        "## Style\nUse four spaces.\n\n"
        "## Database Migrations\nAlways run migrations inside an explicit transaction with rollback tests.\n\n"
        "## Unrelated Section\n" + ("filler text " * 200) + "\n",
        encoding="utf-8",
    )
    skill_dir = repo / ".agents" / "skills" / "db-migrate"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: db-migrate\n"
        "description: Safe schema migration workflow with rollback verification\n"
        "---\n\n"
        "# Instructions\nNever auto-run this.\n",
        encoding="utf-8",
    )
    (repo / "secrets.md").write_text("SECRET_TOKEN=topsecret\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")

    res = search_guidance(repo, "migration rollback")
    assert res["untrusted_data"] is True
    assert res["auto_executed"] is False
    assert res["auto_promoted"] is False
    paths = [item["path"] for item in res["items"]]
    assert "AGENTS.md" in paths
    assert ".agents/skills/db-migrate/SKILL.md" in paths
    assert "secrets.md" not in paths

    agents_hit = next(i for i in res["items"] if i["path"] == "AGENTS.md")
    assert agents_hit["heading"] == "Database Migrations"
    assert "filler text" not in agents_hit["snippet"]

    skill_hit = next(i for i in res["items"] if i["kind"] == "skill")
    assert skill_hit["name"] == "db-migrate"
    assert "rollback verification" in skill_hit["description"]


def test_symbol_graph_and_dependency_aware_recall(tmp_path: Path):
    repo = _init_repo(tmp_path)
    (repo / "db.py").write_text(
        "class WriteLock:\n    pass\n\ndef commit_tx():\n    return True\n",
        encoding="utf-8",
    )
    (repo / "service.py").write_text(
        "from db import commit_tx\n\ndef save_user():\n    return commit_tx()\n",
        encoding="utf-8",
    )
    (repo / "unrelated.py").write_text("def noop():\n    return None\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")

    graph = build_symbol_graph(repo)
    assert "db.py" in graph["imports"]["service.py"]
    assert "service.py" in graph["imported_by"]["db.py"]

    rel = related_files(repo, paths=["service.py"], depth=1)
    assert "db.py" in rel["related_paths"]
    assert "unrelated.py" not in rel["related_paths"]

    with RepositoryMemory(repo, "agent-1", home=tmp_path / "home") as mem:
        mem.remember(
            "Revalidate transaction revision inside WriteLock before committing",
            files=["db.py"],
            symbols=["WriteLock"],
        )
        hits = mem.recall(
            "transaction revision",
            paths=["service.py"],
            expand_graph=True,
        )
        assert len(hits.items) == 1
        assert "WriteLock" in hits.items[0].record.text

        # MCP search_guidance tool works when code=True and never promotes into memory.
        mcp_resp = mcp_handle(
            mem,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "search_guidance", "arguments": {"query": "migration"}},
            },
            code=True,
        )
        assert mcp_resp is not None
        assert "result" in mcp_resp
        assert not mcp_resp["result"].get("isError")
