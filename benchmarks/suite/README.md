# SpecMem B0–B5 Reproducible Benchmark Suite

Frozen, publicly reproducible benchmark harness comparing **published PyPI `specmem==1.0.0b2`** (and its 6 internal ablations) against Tier 1 local coding-agent memory baselines and Tier 2 conditional adapters.

## Governance & Audit Gates

- **B0 (Current phase):** Harness, frozen [manifest.json](manifest.json) + [manifest.sha256](manifest.sha256), competitor adapters, and SpecMem ablations built by Gemini; **pre-execution fairness audit owned by Codex** before running B1–B4.
- **Strict track separation:** `offline_retrieval` (deterministic, zero LLM calls) and `live_agent` (LLM-driven executable repository tests) are measured and reported separately.
- **Dual budget modes:** Every arm is evaluated in both `default` (competitor's documented recommended setup) and `equal_600` (capped at 600 recalled tokens).
- **Anti-leakage:** Hidden tests, gold patches, and `.env` files are excluded from all memory indexing (`is_excluded_path()`).
- **MeMoon excluded:** HarnessRouter Terms of Service Section 4.4 restricts competitive benchmarking unless expressly permitted.
- **Pilot rule:** Runs of 20–30 tasks are labeled `pilot_only` and cannot support a global leadership claim; full held-out suites + Codex B5 independent reproduction are required before public claims.

## Run B0 Validation Against Published PyPI `specmem==1.0.0b2` (with `uv`)

```sh
work=$(mktemp -d)
uv venv --python 3.13 "$work/venv"
uv pip install --python "$work/venv/bin/python" --no-deps specmem==1.0.0b2
"$work/venv/bin/python" -I benchmarks/suite/runner.py --mode b0-validate --require-isolated-wheel
```

Zero API keys are required for B0 validation. B1–B4 live execution (`--mode live-agent`) accepts `DASHSCOPE_API_KEY` (or `--api-key-file`) and is gated on `--codex-b0-approved`.
