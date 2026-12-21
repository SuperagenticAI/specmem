"""Pinned 34-task loader, corpus verifier, and external executable grader for `agent-memory-bench`.

Pinned upstream commit: `f460123bf7cc951bf09af8ccb37135d365c42211`
(https://github.com/GiulioDER/agent-memory-bench)

Guarantees:
- Verifies clean Git HEAD == PINNED_AMB_COMMIT and all 196 corpus/manifest.json SHA-256s.
- Keeps `oracles/`, `reference/`, and `checker.py` strictly OUTSIDE the agent trial checkout.
- Reads recorded JSONL session transcripts from `corpus/sessions/` and splits long sessions
  into bounded turn windows so no transcript is dropped under `equal_600`.
- Propagates checker crashes/timeouts as `RuntimeError` (infrastructure error), never as
  ordinary agent test rejections.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PINNED_AMB_COMMIT = "f460123bf7cc951bf09af8ccb37135d365c42211"


@dataclass(frozen=True)
class AmbTask:
    task_id: str
    kind: str
    split: str  # "dev" or "eval"
    prompt: str
    memory_bundle_id: str
    precursor_texts: tuple[str, ...]
    tree_dir: Path
    checker_path: Path
    oracle_dir: Path
    task_sha256: str


def verify_amb_checkout(amb_root: str | Path) -> dict[str, Any]:
    """Verify *amb_root* is a clean Git checkout at PINNED_AMB_COMMIT with intact 196-file corpus."""
    root = Path(amb_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"agent-memory-bench checkout not found: {root}")
    try:
        head = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.PIPE,
            timeout=10,
        ).strip()
        dirty = subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain"],
            text=True,
            stderr=subprocess.PIPE,
            timeout=10,
        ).strip()
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError(f"Not a valid Git checkout of agent-memory-bench: {root}") from exc

    if head != PINNED_AMB_COMMIT:
        raise ValueError(
            f"agent-memory-bench commit mismatch: expected {PINNED_AMB_COMMIT}, got {head}"
        )
    if dirty:
        raise ValueError(f"agent-memory-bench checkout is dirty (uncommitted changes present)")

    manifest_file = root / "corpus" / "manifest.json"
    if not manifest_file.is_file():
        raise ValueError(f"Missing corpus/manifest.json in {root}")
    sessions = json.loads(manifest_file.read_text(encoding="utf-8")).get("sessions")
    if not isinstance(sessions, dict) or len(sessions) != 196:
        raise ValueError(
            f"Unexpected corpus/manifest.json session count: {len(sessions) if isinstance(sessions, dict) else 0}"
        )
    for rel, expected_sha in sessions.items():
        fpath = root / "corpus" / rel
        if not fpath.is_file():
            raise ValueError(f"Missing corpus session file: {rel}")
        actual = hashlib.sha256(fpath.read_bytes()).hexdigest()
        if actual != expected_sha:
            raise ValueError(f"Corpus SHA-256 mismatch for {rel}: expected {expected_sha}, got {actual}")

    return {"pinned_commit": head, "corpus_sessions_verified": len(sessions)}


def _sha256_files(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        if p.is_file():
            h.update(p.name.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def _extract_jsonl_turns(jsonl_path: Path, *, max_chunk_chars: int = 1200) -> list[str]:
    """Extract clean, bounded turn windows from a recorded JSONL session file."""
    chunks: list[str] = []
    current: list[str] = []
    cur_len = 0
    for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        # Extract user/assistant text from Claude/generic JSONL session records.
        msg = obj.get("message") if isinstance(obj, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else obj.get("content") if isinstance(obj, dict) else None
        text_parts: list[str] = []
        if isinstance(content, str):
            text_parts.append(content.strip())
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                    text_parts.append(item["text"].strip())
        piece = " ".join(p for p in text_parts if p)
        if not piece:
            continue
        if len(piece) > max_chunk_chars:
            if current:
                chunks.append("\n".join(current))
                current = []
                cur_len = 0
            for i in range(0, len(piece), max_chunk_chars):
                chunks.append(piece[i : i + max_chunk_chars])
            continue
        if cur_len + len(piece) > max_chunk_chars and current:
            chunks.append("\n".join(current))
            current = [piece]
            cur_len = len(piece)
        else:
            current.append(piece)
            cur_len += len(piece) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def load_corpus_windows(
    amb_root: str | Path,
    task_id: str,
    *,
    distractor_count: int = 10,
    max_chunk_chars: int = 1200,
    distractors_first: bool = True,
) -> tuple[list[str], str, list[str]]:
    """Load ordered bounded turn windows from verified `corpus/manifest.json` sessions.

    Uses exact task-ID directory membership (`sessions/<task_id>/...`) plus a
    deterministic slice of `distractors/` sessions. When `distractors_first=True`
    (default), distractors are placed before task sessions so naive prefix-truncating
    baselines (`append_only_notes`) cannot gain an artificial head-of-file bias.
    """
    root = Path(amb_root).resolve()
    manifest_file = root / "corpus" / "manifest.json"
    sessions_map: dict[str, str] = json.loads(manifest_file.read_text(encoding="utf-8")).get("sessions", {})

    exact_prefix = f"sessions/{task_id}/"
    task_keys = sorted(k for k in sessions_map if k.startswith(exact_prefix))
    distractor_keys = sorted(k for k in sessions_map if k.startswith("distractors/"))[: max(0, int(distractor_count))]
    selected_keys = (distractor_keys + task_keys) if distractors_first else (task_keys + distractor_keys)

    windows: list[str] = []
    for rel in selected_keys:
        fpath = root / "corpus" / rel
        if fpath.is_file():
            windows.extend(_extract_jsonl_turns(fpath, max_chunk_chars=max_chunk_chars))

    h = hashlib.sha256()
    for k in selected_keys:
        h.update(k.encode("utf-8"))
        h.update(b"\0")
    for w in windows:
        h.update(w.encode("utf-8"))
        h.update(b"\0")
    return windows, h.hexdigest(), selected_keys


def _read_precursors(task_dir: Path) -> tuple[str, ...]:
    precursors_dir = task_dir / "precursors"
    if not precursors_dir.is_dir():
        return ()
    texts: list[str] = []
    for pdir in sorted(d for d in precursors_dir.iterdir() if d.is_dir()):
        parts: list[str] = []
        for fname in ("prompt.txt", "followup.txt"):
            fpath = pdir / fname
            if fpath.is_file():
                body = fpath.read_text(encoding="utf-8", errors="replace").strip()
                if body:
                    parts.append(body)
        if parts:
            texts.append("\n\n".join(parts))
    return tuple(texts)


def load_amb_tasks(amb_root: str | Path, *, verify_pin: bool = True) -> list[AmbTask]:
    """Load all 34 tasks from a verified local clone of `agent-memory-bench`."""
    root = Path(amb_root).resolve()
    if verify_pin:
        verify_amb_checkout(root)
    tasks_dir = root / "tasks"
    oracles_dir = root / "oracles"
    if not tasks_dir.is_dir() or not oracles_dir.is_dir():
        raise ValueError(f"Not a valid agent-memory-bench checkout: {root}")

    tasks: list[AmbTask] = []
    for task_json in sorted(tasks_dir.glob("*/task.json")):
        tdir = task_json.parent
        meta = json.loads(task_json.read_text(encoding="utf-8"))
        task_id = str(meta["task_id"])
        tree_dir = tdir / "tree"
        checker_path = tdir / "checker.py"
        oracle_dir = oracles_dir / task_id
        if not tree_dir.is_dir() or not checker_path.is_file() or not oracle_dir.is_dir():
            raise ValueError(f"Incomplete task fixture or missing oracle for {task_id}")
        split = "dev" if task_id.startswith(("smoke-", "fa-")) else "eval"
        precursors = _read_precursors(tdir)
        digest = _sha256_files([task_json, checker_path])
        tasks.append(
            AmbTask(
                task_id=task_id,
                kind=str(meta.get("kind") or "primary"),
                split=split,
                prompt=str(meta["prompt"]),
                memory_bundle_id=str(meta.get("memory_bundle_id") or ""),
                precursor_texts=precursors,
                tree_dir=tree_dir,
                checker_path=checker_path,
                oracle_dir=oracle_dir,
                task_sha256=digest,
            )
        )
    if len(tasks) != 34:
        raise ValueError(f"Expected 34 pinned agent-memory-bench tasks, found {len(tasks)}")
    return tasks


def materialize_amb_task_tree(task: AmbTask, dest_dir: Path) -> Path:
    """Copy a task's clean `tree/` into a brand-new Git checkout (zero oracles/checkers)."""
    dst = Path(dest_dir).resolve()
    if dst.exists():
        raise FileExistsError(f"Refusing to overwrite preexisting task directory: {dst}")
    shutil.copytree(task.tree_dir, dst, symlinks=False)
    subprocess.run(["git", "init", "-q", str(dst)], check=True)
    subprocess.run(["git", "-C", str(dst), "config", "user.email", "amb@example.com"], check=True)
    subprocess.run(["git", "-C", str(dst), "config", "user.name", "AMB"], check=True)
    subprocess.run(["git", "-C", str(dst), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(dst), "commit", "-q", "--allow-empty", "-m", f"amb {task.task_id}"],
        check=True,
    )
    return dst


def run_amb_checker(
    amb_root: str | Path,
    task: AmbTask,
    workdir: Path,
    *,
    timeout_seconds: int = 30,
) -> tuple[bool, str]:
    """Execute external `checker.py` against `oracles/<task_id>/` in a subprocess.

    Raises `RuntimeError` on checker crash or malformed output so grader
    infrastructure failures are never confused with ordinary agent rejections.
    """
    root = Path(amb_root).resolve()
    script = (
        "import importlib.util, json, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "spec = importlib.util.spec_from_file_location('amb_checker', sys.argv[2])\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "ok, msg = mod.check(Path(sys.argv[3]), Path(sys.argv[4]))\n"
        "print(json.dumps({'passed': bool(ok), 'message': str(msg)}))\n"
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            script,
            str(root),
            str(task.checker_path),
            str(workdir.resolve()),
            str(task.oracle_dir.resolve()),
        ],
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Grader infrastructure failure for {task.task_id} (exit {proc.returncode}): "
            f"{proc.stderr.strip()[:400]}"
        )
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError(f"Grader produced empty output for {task.task_id}")
    try:
        payload = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Grader produced invalid JSON for {task.task_id}: {exc}") from exc
    return bool(payload["passed"]), str(payload["message"])


def summarize_amb_loader(amb_root: str | Path) -> dict[str, Any]:
    """Verify the pinned checkout + 196 corpus files and return a frozen 34-task inventory."""
    pin_info = verify_amb_checkout(amb_root)
    tasks = load_amb_tasks(amb_root, verify_pin=False)
    dev_ids = [t.task_id for t in tasks if t.split == "dev"]
    eval_ids = [t.task_id for t in tasks if t.split == "eval"]
    h = hashlib.sha256()
    for t in tasks:
        h.update(f"{t.task_id}:{t.task_sha256}\n".encode("utf-8"))
    return {
        "pinned_commit": pin_info["pinned_commit"],
        "corpus_sessions_verified": pin_info["corpus_sessions_verified"],
        "total_tasks": len(tasks),
        "dev_count": len(dev_ids),
        "eval_count": len(eval_ids),
        "dev_ids": dev_ids,
        "eval_ids": eval_ids,
        "loader_digest_sha256": h.hexdigest(),
    }
