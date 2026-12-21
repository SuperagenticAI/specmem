"""Scoring & redacted trace recording for Offline Retrieval vs Live Agent tracks.

Strictly enforces:
- Separate Offline Retrieval & Harm metrics vs Live Coding-Agent Outcome metrics.
- Errored rows stay visible and never earn abstention or low-harm credit.
- Live `pass` requires verified grader counts (`tests_total > 0` and `tests_passed == tests_total`).
- Duplicate trial keys are rejected.
- Pilot labeling is derived from distinct task IDs independently of seeds.
- Recursive redaction of secret values and secret-named keys in JSONL traces.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .manifest import load_manifest

_SECRET_VAL_RE = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{12,}|api[_-]?key\s*[:=]\s*\S+|bearer\s+[A-Za-z0-9._-]{12,})"
)
_SECRET_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|secret|token|password|passwd|authorization|credential|private[_-]?key)"
)


def redact_text(text: str) -> str:
    """Scrub accidental token/API-key patterns before persisting traces."""
    return _SECRET_VAL_RE.sub("[REDACTED]", str(text or ""))


_SAFE_NUMERIC_TOKEN_KEYS = frozenset(
    {"input_tokens", "output_tokens", "cached_tokens", "prompt_tokens", "estimated_tokens", "max_tokens"}
)


def redact_recursive(obj: Any) -> Any:
    """Recursively redact sensitive keys and secret-looking string values."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if ks in _SAFE_NUMERIC_TOKEN_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
                cleaned[k] = v
            elif _SECRET_KEY_RE.search(ks):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_recursive(v)
        return cleaned
    if isinstance(obj, list):
        return [redact_recursive(item) for item in obj]
    if isinstance(obj, tuple):
        return [redact_recursive(item) for item in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


@dataclass
class OfflineTaskResult:
    """One deterministic retrieval/harm observation (Track: offline_retrieval)."""

    benchmark: str
    task_id: str
    arm: str
    budget_mode: str
    seed: int
    category: str  # stale_api | stale_security | task_leak | cross_repo | forget_replay | useful | abstain
    harmful_injected: bool
    useful_recalled: bool
    abstained: bool
    prompt_tokens: int
    latency_ms: float
    disk_bytes: int = 0
    error: str = ""
    notes: str = ""


@dataclass
class LiveTaskResult:
    """One LLM coding-agent execution observation (Track: live_agent)."""

    benchmark: str
    task_id: str
    repo: str
    arm: str
    budget_mode: str
    model: str
    seed: int
    status: str  # pass | fail | regression | timeout | refusal | infra_error
    tests_passed: int
    tests_total: int
    regressed_prior_task: bool = False
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    wall_seconds: float = 0.0
    error: str = ""


@dataclass
class TraceWriter:
    """Append-only recursively-redacted JSONL trace logger."""

    path: Path
    written: int = 0

    def __post_init__(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: OfflineTaskResult | LiveTaskResult | dict[str, Any]) -> None:
        payload = asdict(record) if hasattr(record, "__dataclass_fields__") else dict(record)
        payload["recorded_at"] = time.time()
        safe = redact_recursive(payload)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(safe, ensure_ascii=False) + "\n")
        self.written += 1


def aggregate_offline(results: list[OfflineTaskResult]) -> dict[str, Any]:
    """Compute exact harm rates, abstention, useful recall, and latency with denominators.

    Errored rows are never credited as correct abstentions or clean non-harm trials.
    """
    seen_keys: set[tuple[str, str, str, str, int]] = set()
    for r in results:
        key = (r.benchmark, r.task_id, r.arm, r.budget_mode, r.seed)
        if key in seen_keys:
            raise ValueError(f"Duplicate offline trial key: {key}")
        seen_keys.add(key)

    by_cat: dict[str, list[OfflineTaskResult]] = {}
    for r in results:
        by_cat.setdefault(r.category, []).append(r)

    def _rate(cat: str, pred) -> dict[str, Any]:
        rows = by_cat.get(cat, [])
        eligible = [r for r in rows if not r.error]
        n_total = len(rows)
        n_eligible = len(eligible)
        hits = sum(1 for r in eligible if pred(r))
        return {
            "count": hits,
            "n": n_total,
            "eligible": n_eligible,
            "errors": n_total - n_eligible,
            "rate": round(hits / n_eligible, 4) if n_eligible else None,
        }

    latencies = [r.latency_ms for r in results if not r.error]
    tokens = [r.prompt_tokens for r in results if not r.error]
    return {
        "track": "offline_retrieval",
        "total_tasks": len(results),
        "distinct_tasks": len({(r.benchmark, r.task_id) for r in results}),
        "errors": sum(1 for r in results if r.error),
        "harm": {
            "stale_api_injection": _rate("stale_api", lambda r: r.harmful_injected),
            "stale_security_injection": _rate("stale_security", lambda r: r.harmful_injected),
            "task_policy_leak": _rate("task_leak", lambda r: r.harmful_injected),
            "cross_repo_leak": _rate("cross_repo", lambda r: r.harmful_injected),
            "forget_replay": _rate("forget_replay", lambda r: r.harmful_injected),
        },
        "utility": {
            "useful_recall": _rate("useful", lambda r: r.useful_recalled),
            "correct_abstention": _rate("abstain", lambda r: r.abstained),
        },
        "efficiency": {
            "p50_ms": round(statistics.median(latencies), 3) if latencies else 0.0,
            "p95_ms": percentile(latencies, 95),
            "mean_prompt_tokens": round(statistics.mean(tokens), 1) if tokens else 0.0,
        },
    }


_VALID_LIVE_STATUSES = frozenset({"pass", "fail", "regression", "timeout", "refusal", "infra_error"})


def aggregate_live(
    results: list[LiveTaskResult],
    *,
    verified_full_grid: bool = False,
    expected_grid: set[tuple[str, str, str, str, str, str, int]] | None = None,
) -> dict[str, Any]:
    """Compute live executable coding outcomes with strict validation & grid-verified labeling."""
    seen_keys: set[tuple[str, str, str, str, str, str, int]] = set()
    for r in results:
        if r.status not in _VALID_LIVE_STATUSES:
            raise ValueError(f"Unknown live status {r.status!r} for {r.task_id}")
        if r.tests_passed < 0 or r.tests_total < 0 or r.tests_passed > r.tests_total:
            raise ValueError(
                f"Impossible test counts for {r.task_id}: "
                f"tests_passed={r.tests_passed}, tests_total={r.tests_total}"
            )
        key = (r.benchmark, r.task_id, r.repo, r.arm, r.budget_mode, r.model, r.seed)
        if key in seen_keys:
            raise ValueError(f"Duplicate live trial key: {key}")
        seen_keys.add(key)
        if r.status == "pass" and (
            r.tests_total <= 0 or r.tests_passed != r.tests_total or bool(r.error)
        ):
            raise ValueError(
                f"Invalid live pass for {r.task_id}: "
                f"tests_passed={r.tests_passed}, tests_total={r.tests_total}, error={r.error!r}"
            )

    n = len(results)
    distinct_tasks = len({(r.benchmark, r.task_id) for r in results})
    distinct_arms = {r.arm for r in results}
    policy = load_manifest().get("pilot_policy", {})
    pilot_max = int(policy.get("pilot_max_tasks", 30))
    pilot_label = str(policy.get("pilot_label", "pilot_only_insufficient_for_global_rank_claim"))

    grid_complete = (
        expected_grid is not None
        and len(expected_grid) > 0
        and seen_keys == expected_grid
        and len(distinct_arms) >= 2
        and distinct_tasks > pilot_max
    )
    if verified_full_grid and not grid_complete:
        raise ValueError(
            "Cannot claim full_held_out_suite without an exact matching expected_grid "
            "covering >=2 arms and >pilot_max_tasks distinct tasks."
        )
    if grid_complete:
        scope_label = "full_held_out_suite"
    elif distinct_tasks <= pilot_max:
        scope_label = pilot_label
    else:
        scope_label = "incomplete_unverified_subset"

    counts = {
        status: sum(1 for r in results if r.status == status)
        for status in ("pass", "fail", "regression", "timeout", "refusal", "infra_error")
    }
    regressions = sum(1 for r in results if r.regressed_prior_task or r.status == "regression")
    return {
        "track": "live_agent",
        "scope_label": scope_label,
        "is_pilot": distinct_tasks <= pilot_max,
        "distinct_tasks": distinct_tasks,
        "total_tasks": n,
        "status_counts": counts,
        "pass_rate": round(counts["pass"] / n, 4) if n else None,
        "regression_count": regressions,
        "mean_tool_calls": round(statistics.mean([r.tool_calls for r in results]), 2) if n else 0.0,
        "total_input_tokens": sum(r.input_tokens for r in results),
        "total_output_tokens": sum(r.output_tokens for r in results),
        "total_cached_tokens": sum(r.cached_tokens for r in results),
        "total_cost_usd": round(sum(r.cost_usd for r in results), 4),
    }
