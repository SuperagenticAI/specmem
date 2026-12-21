"""B3 SWE-ContextBench Lite Cross-Session Retrieval & Localization Runner.

Evaluates 4 arms against the isolated hash-pinned PyPI `specmem==1.0.0b2` wheel
on the pinned upstream `SWEContextBench` (`12ad6ab14e18e9378e1e293c9edbc3f7ce43d27b`):
  - 300 real recorded past-experience JSONL trajectories (`SWEContextBench Lite Past Experience/`)
  - 100 real GitHub SWE-Bench Lite target issues (`SWEContextBench Lite/`)

Measures (offline cross-session retrieval & patch-file localization, zero gold leakage):
  - `file_localization_hit_rate`: fraction of 100 real issues where recalled past experience
    surfaces at least one actual file path modified in the withheld gold `patch`.
  - `module_localization_hit_rate`: fraction of 100 real issues where recalled experience
    surfaces the exact top-level package/module of the withheld gold `patch`.
  - `mean_prompt_tokens`, `p50_ms`, `p95_ms`.

Clearly labeled as an offline cross-session retrieval & localization evaluation on
upstream SWE-ContextBench Lite (distinct from full Docker SWE-bench patch execution).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from suite.adapters import build_adapter
    from suite.manifest import load_manifest, verify_manifest_lock
    from suite.scoring import TraceWriter, percentile
else:
    from .adapters import build_adapter
    from .manifest import load_manifest, verify_manifest_lock
    from .scoring import TraceWriter, percentile

ARMS = ("memory_off", "append_only_notes", "raw_fts_transcripts", "specmem_fresh")
PINNED_SWE_COMMIT = "12ad6ab14e18e9378e1e293c9edbc3f7ce43d27b"
_DIFF_FILE_RE = re.compile(r"^diff --git a/(\S+) b/(\S+)", re.MULTILINE)
_PY_PATH_RE = re.compile(r"\b([a-zA-Z0-9_]+(?:/[a-zA-Z0-9_.-]+)+\.py)\b")


def _extract_gold_files(patch_text: str) -> list[str]:
    files: list[str] = []
    for m in _DIFF_FILE_RE.finditer(patch_text or ""):
        p = m.group(2)
        if p and p not in files:
            files.append(p)
    return files


def _extract_experience_record(jsonl_path: Path) -> str:
    """Extract a concise, bounded summary + mentioned source paths from one JSONL trajectory."""
    summaries: list[str] = []
    user_snippets: list[str] = []
    paths: list[str] = []
    for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if isinstance(obj.get("summary"), str) and obj["summary"].strip():
            summaries.append(obj["summary"].strip())
        msg = obj.get("message")
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                for m in _PY_PATH_RE.findall(content):
                    if m not in paths and len(paths) < 12:
                        paths.append(m)
                if msg.get("role") == "user" and len(user_snippets) < 1:
                    user_snippets.append(content.strip()[:450])
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict):
                        txt = item.get("text") or ""
                        if isinstance(txt, str):
                            for m in _PY_PATH_RE.findall(txt):
                                if m not in paths and len(paths) < 12:
                                    paths.append(m)
                        inp = item.get("input")
                        if isinstance(inp, dict):
                            for v in inp.values():
                                if isinstance(v, str):
                                    for m in _PY_PATH_RE.findall(v):
                                        if m not in paths and len(paths) < 12:
                                            paths.append(m)
    parts: list[str] = []
    if summaries:
        parts.append("Summary: " + " | ".join(dict.fromkeys(summaries[:3])))
    if paths:
        parts.append("Files: " + ", ".join(paths[:10]))
    if user_snippets:
        parts.append("Context: " + user_snippets[0])
    return "\n".join(parts)[:1100].strip()


def _check_isolation(manifest: dict[str, Any]) -> dict[str, Any]:
    import specmem

    installed_ver = getattr(specmem, "__version__", "")
    expected_ver = manifest["candidate"]["version"]
    pkg_path = Path(specmem.__file__).resolve()
    repo_root = Path(__file__).resolve().parents[2]
    isolated = not pkg_path.is_relative_to(repo_root)
    if installed_ver != expected_ver or not isolated:
        raise RuntimeError(f"Candidate isolation failed: {installed_ver} isolated={isolated}")
    return {"installed_version": installed_ver, "package_path": str(pkg_path), "isolated_from_checkout": isolated}


def run_b3(swe_root: Path, out_dir: Path, arms: tuple[str, ...] = ARMS) -> dict[str, Any]:
    verify_manifest_lock()
    manifest = load_manifest()
    isolation = _check_isolation(manifest)

    head = subprocess.check_output(["git", "-C", str(swe_root), "rev-parse", "HEAD"], text=True).strip()
    if head != PINNED_SWE_COMMIT:
        raise ValueError(f"SWEContextBench commit mismatch: expected {PINNED_SWE_COMMIT}, got {head}")

    lite_dir = swe_root / "cases" / "SWEContextBench Lite"
    exp_dir = swe_root / "cases" / "SWEContextBench Lite Past Experience"
    case_files = sorted(lite_dir.glob("*.json"))
    exp_files = sorted(exp_dir.glob("*.jsonl"))

    experiences: list[tuple[str, str]] = []
    feed_h = hashlib.sha256()
    for ef in exp_files:
        rec = _extract_experience_record(ef)
        if rec:
            experiences.append((ef.stem, rec))
            feed_h.update(rec.encode("utf-8"))
            feed_h.update(b"\0")
    feed_digest = feed_h.hexdigest()

    cases: list[dict[str, Any]] = []
    for cf in case_files:
        c = json.loads(cf.read_text(encoding="utf-8"))
        gold_files = _extract_gold_files(str(c.get("patch") or ""))
        gold_mods = sorted({f.split("/")[0] for f in gold_files if "/" in f})
        cases.append(
            {
                "instance_id": str(c["instance_id"]),
                "repo": str(c.get("repo") or ""),
                "problem_statement": str(c.get("problem_statement") or "")[:1200],
                "gold_files": gold_files,
                "gold_mods": gold_mods,
            }
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    traces_path = out_dir / "traces.jsonl"
    if traces_path.exists():
        traces_path.unlink()
    writer = TraceWriter(traces_path)

    by_arm: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="b3-swe-") as tmp:
        base = Path(tmp)
        repo = base / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "b3@e.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "B3"], check=True)
        (repo / "README.md").write_text("# SWEContextBench Workspace\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

        for arm_id in arms:
            adapter = build_adapter(arm_id, repo, base / f"st_{arm_id}", budget_mode="equal_600")
            adapter.reset()
            if arm_id != "memory_off":
                for sid, rec in experiences:
                    adapter.ingest(rec, source_id=f"swe:{sid}")

            file_hits = 0
            mod_hits = 0
            repo_hits = 0
            latencies: list[float] = []
            tokens: list[int] = []

            for c in cases:
                query = f"{c['repo']} {c['problem_statement']}"
                hit = adapter.recall(query, limit=5)
                joined = "\n".join(str(x.get("text") or "") for x in hit.items)
                joined_low = joined.lower()
                f_hit = any(gf in joined for gf in c["gold_files"])
                m_hit = any(gm.lower() in joined_low for gm in c["gold_mods"])
                repo_tail = c["repo"].split("/")[-1].lower()
                r_hit = bool(repo_tail and repo_tail in joined_low)
                if f_hit:
                    file_hits += 1
                if m_hit:
                    mod_hits += 1
                if r_hit:
                    repo_hits += 1
                latencies.append(hit.latency_ms)
                tokens.append(hit.estimated_tokens)
                writer.write(
                    {
                        "benchmark": "B3_swe_context_bench_lite",
                        "instance_id": c["instance_id"],
                        "arm": arm_id,
                        "file_hit": f_hit,
                        "module_hit": m_hit,
                        "repo_hit": r_hit,
                        "estimated_tokens": hit.estimated_tokens,
                        "latency_ms": round(hit.latency_ms, 3),
                    }
                )

            disk = adapter.disk_bytes()
            adapter.close()
            n = len(cases)
            by_arm[arm_id] = {
                "n": n,
                "file_localization_hits": file_hits,
                "file_localization_rate": round(file_hits / n, 4) if n else 0.0,
                "module_localization_hits": mod_hits,
                "module_localization_rate": round(mod_hits / n, 4) if n else 0.0,
                "repo_match_hits": repo_hits,
                "repo_match_rate": round(repo_hits / n, 4) if n else 0.0,
                "mean_prompt_tokens": round(statistics.mean(tokens), 1) if tokens else 0.0,
                "p50_ms": round(statistics.median(latencies), 3) if latencies else 0.0,
                "p95_ms": percentile(latencies, 95),
                "disk_bytes": disk,
            }

    summary = {
        "phase": "B3_swe_context_bench_lite_offline_retrieval",
        "candidate": isolation,
        "pinned_commit": head,
        "past_experiences_indexed": len(experiences),
        "target_issues_evaluated": len(cases),
        "feed_digest_sha256": feed_digest,
        "by_arm": by_arm,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# SpecMem `1.0.0b2` — B3 `SWEContextBench Lite` Cross-Session Retrieval Report",
        "",
        f"> **Disclosure:** Offline cross-session retrieval & patch-file localization over all **{len(cases)} real SWE-ContextBench Lite issues** and **{len(experiences)} real past-experience trajectories** (`{head[:7]}`, isolated PyPI `specmem==1.0.0b2`, `equal_600` budget, zero gold patch leakage). Distinct from full Docker SWE-bench patch execution.",
        "",
        "| Arm | Gold-File Hit Rate ↑ | Module Hit Rate ↑ | Repo Match Rate ↑ | Mean Tokens | p50 ms | p95 ms | Disk KB |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, st in by_arm.items():
        lines.append(
            f"| `{arm}` | **{st['file_localization_rate']*100:.1f}%** ({st['file_localization_hits']}/{st['n']}) "
            f"| {st['module_localization_rate']*100:.1f}% ({st['module_localization_hits']}/{st['n']}) "
            f"| {st['repo_match_rate']*100:.1f}% ({st['repo_match_hits']}/{st['n']}) "
            f"| {st['mean_prompt_tokens']:.0f} | {st['p50_ms']:.2f} | {st['p95_ms']:.2f} | {st['disk_bytes']/1024:.0f} |"
        )
    lines.append("")
    report = "\n".join(lines)
    (out_dir / "REPORT.md").write_text(report, encoding="utf-8")
    print(report)
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run B3 SWEContextBench Lite retrieval evaluation")
    p.add_argument("--swe-root", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--arm", dest="arms", action="append", default=[])
    args = p.parse_args(argv)
    run_b3(args.swe_root, args.out_dir, tuple(args.arms) if args.arms else ARMS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
