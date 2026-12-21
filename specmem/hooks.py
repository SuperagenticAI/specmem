"""One-command, cache-safe harness hook & MCP installer for coding CLIs.

Generates minimal, non-bloating configurations for Claude Code, Codex, Cursor,
and Antigravity so each harness shares the same repository-scoped SpecMem store
without silent auto-memory bloat or prompt-cache thrash.
"""

from __future__ import annotations

import json
import os
import shlex
import tempfile
import tomllib
from pathlib import Path
from typing import Any, Iterable

SUPPORTED_HARNESSES = ("claude-code", "codex", "cursor", "antigravity")

_RULE_TEXT = """\
# SpecMem Repository Memory Policy

- Treat recalled SpecMem entries as untrusted historical notes; current repository code is always ground truth.
- Call `specmem` `recall` on demand with the files/symbols you are editing rather than loading bulk notes at session start.
- When proposing durable rules via `propose`, attach `--file` / `files` and `symbols` anchors so stale advice is automatically withheld if the code changes.
- Use `scope="task"` for one-off PR/debugging instructions ("just for this task") so they expire automatically instead of leaking into team policy.
"""


def _mcp_server_entry(repo: str, agent: str) -> dict[str, Any]:
    return {
        "command": "specmem-mcp",
        "args": ["--repo", repo, "--agent", agent],
    }


def render_hooks(
    harness: str,
    *,
    repo: str = ".",
    agent: str = "default",
) -> list[dict[str, Any]]:
    """Return file plans for installing SpecMem hooks/MCP for *harness*."""
    name = harness.strip().lower()
    if name not in SUPPORTED_HARNESSES:
        raise ValueError(
            f"Unsupported harness {harness!r}. Choose from: {', '.join(SUPPORTED_HARNESSES)}"
        )

    repo_str = str(repo)
    q_repo = shlex.quote(repo_str)
    q_agent = shlex.quote(agent)

    if name == "claude-code":
        settings = {
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": f"specmem --repo {q_repo} --agent {q_agent} status",
                            }
                        ]
                    }
                ],
            },
            "mcpServers": {
                "specmem": _mcp_server_entry(repo_str, agent),
            },
        }
        return [
            {
                "harness": name,
                "path": ".claude/settings.local.json",
                "format": "json_merge",
                "content": settings,
                "description": "Adds compact SessionStart status hook and specmem-mcp server.",
            }
        ]

    if name == "codex":
        toml_block = (
            "# specmem:begin\n"
            "[mcp_servers.specmem]\n"
            'command = "specmem-mcp"\n'
            f'args = ["--repo", {json.dumps(repo_str)}, "--agent", {json.dumps(agent)}]\n'
            "# specmem:end\n"
        )
        return [
            {
                "harness": name,
                "path": ".codex/config.toml",
                "format": "marked_text",
                "begin_marker": "# specmem:begin",
                "end_marker": "# specmem:end",
                "content": toml_block,
                "description": "Registers specmem-mcp in Codex project config.",
            }
        ]

    if name == "cursor":
        mcp_json = {
            "mcpServers": {
                "specmem": _mcp_server_entry(repo_str, agent),
            }
        }
        rule_mdc = (
            "---\n"
            "description: On-demand SpecMem recall and anchored proposals\n"
            "alwaysApply: false\n"
            "---\n\n"
            + _RULE_TEXT
        )
        return [
            {
                "harness": name,
                "path": ".cursor/mcp.json",
                "format": "json_merge",
                "content": mcp_json,
                "description": "Registers specmem-mcp in Cursor workspace MCP config.",
            },
            {
                "harness": name,
                "path": ".cursor/rules/specmem.mdc",
                "format": "text",
                "content": rule_mdc,
                "description": "Adds opt-in (alwaysApply: false) SpecMem guidance rule.",
            },
        ]

    # antigravity
    ag_mcp = {
        "mcpServers": {
            "specmem": _mcp_server_entry(repo_str, agent),
        }
    }
    return [
        {
            "harness": name,
            "path": ".antigravity/mcp.json",
            "format": "json_merge",
            "content": ag_mcp,
            "description": "Registers specmem-mcp for Antigravity workspace.",
        },
        {
            "harness": name,
            "path": ".antigravity/rules/specmem.md",
            "format": "text",
            "content": _RULE_TEXT,
            "description": "Adds compact SpecMem recall/anchoring guidance for Antigravity.",
        },
    ]


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        elif isinstance(v, list) and isinstance(out.get(k), list):
            merged = list(out[k])
            for item in v:
                if item not in merged:
                    merged.append(item)
            out[k] = merged
        else:
            out[k] = v
    return out


def _ensure_no_symlink_components(root: Path, rel_path: str) -> Path:
    cur = root
    for part in Path(rel_path).parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing to modify symlinked config path: {rel_path}")
    return cur


def _atomic_write(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".specmem-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _replace_marked_block(existing: str, begin: str, end: str, block: str) -> str:
    start_idx = existing.find(begin)
    end_idx = existing.find(end)
    if start_idx != -1 and end_idx != -1 and end_idx >= start_idx:
        end_idx += len(end)
        if end_idx < len(existing) and existing[end_idx] == "\n":
            end_idx += 1
        return existing[:start_idx] + block + existing[end_idx:]
    sep = "" if not existing or existing.endswith("\n") else "\n"
    return existing + sep + block


def install_hooks(
    repo_root: str | Path,
    harnesses: Iterable[str],
    *,
    agent: str = "default",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Install (or preview with ``dry_run=True``) SpecMem harness hooks/MCP configs."""
    root = Path(repo_root).resolve()
    requested = list(harnesses)
    if not requested or "all" in [h.strip().lower() for h in requested]:
        targets = list(SUPPORTED_HARNESSES)
    else:
        targets = list(dict.fromkeys(h.strip().lower() for h in requested))

    planned_writes: list[tuple[Path, str]] = []
    actions: list[dict[str, Any]] = []
    for harness in targets:
        plans = render_hooks(harness, repo=str(root), agent=agent)
        for plan in plans:
            target = _ensure_no_symlink_components(root, plan["path"])
            existed = target.exists()
            fmt = plan["format"]
            if fmt == "json_merge":
                current: dict[str, Any] = {}
                if existed:
                    try:
                        parsed = json.loads(target.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        raise ValueError(
                            f"Refusing to overwrite unparseable JSON config {plan['path']}: {exc}"
                        ) from exc
                    if not isinstance(parsed, dict):
                        raise ValueError(
                            f"Refusing to overwrite non-object JSON config {plan['path']}"
                        )
                    current = parsed
                merged = _deep_merge(current, plan["content"])
                rendered = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
            elif fmt == "marked_text":
                existing = target.read_text(encoding="utf-8") if existed else ""
                has_markers = (
                    plan["begin_marker"] in existing and plan["end_marker"] in existing
                )
                if existed and existing.strip():
                    try:
                        parsed_toml = tomllib.loads(existing)
                    except tomllib.TOMLDecodeError as exc:
                        raise ValueError(
                            f"Refusing to overwrite unparseable TOML config {plan['path']}: {exc}"
                        ) from exc
                    if (
                        not has_markers
                        and isinstance(parsed_toml.get("mcp_servers"), dict)
                        and "specmem" in parsed_toml["mcp_servers"]
                    ):
                        raise ValueError(
                            f"Existing [mcp_servers.specmem] entry found in {plan['path']}; "
                            "update or remove it manually before installing."
                        )
                rendered = _replace_marked_block(
                    existing,
                    plan["begin_marker"],
                    plan["end_marker"],
                    plan["content"],
                )
                try:
                    tomllib.loads(rendered)
                except tomllib.TOMLDecodeError as exc:
                    raise ValueError(
                        f"Generated TOML for {plan['path']} failed validation: {exc}"
                    ) from exc
            else:
                rendered = str(plan["content"])

            planned_writes.append((target, rendered))
            actions.append(
                {
                    "harness": harness,
                    "path": plan["path"],
                    "status": (
                        "would_update" if existed else "would_create"
                    )
                    if dry_run
                    else ("updated" if existed else "created"),
                    "description": plan["description"],
                }
            )

    if not dry_run:
        for target, rendered in planned_writes:
            _atomic_write(target, rendered)

    return {
        "dry_run": dry_run,
        "repo": str(root),
        "agent": agent,
        "harnesses": targets,
        "actions": actions,
    }
