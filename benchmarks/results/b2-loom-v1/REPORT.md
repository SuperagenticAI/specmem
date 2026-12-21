> **Historical output.** The tasks were public and reused. Missing usage appears as zero in legacy JSON. Missing off-baseline comparisons are unavailable. Generated patches were not retained. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B2 `agent-memory-bench` Benchmark Report (Qwen Adaptation)

- **Candidate:** `specmem==1.0.0b2` (isolated PyPI wheel)
- **Model:** `qwen3-coder-flash` (`https://dashscope-intl.aliyuncs.com/compatible-mode/v1`, temperature `0.0`)
- **Upstream Suite:** `agent-memory-bench` @ `f460123bf7cc951bf09af8ccb37135d365c42211` (`34` tasks, `196` verified JSONL corpus sessions)
- **Budget Mode:** `equal_600` (max 2,400 rendered chars / 600 est. tokens) · Distractors per task: `10`
- **Repetition ID:** `rep-loom-v1` · Grid Coverage: **34/34**

## Primary 32-Task Public Task Evaluation (Excludes `fa-dedup-key` dev & `ts-dedup-order` smoke)

| Arm | Pass | Fail | Infra/Timeout | Pass Rate | Wins vs OFF | Losses vs OFF | Net | Input Tokens | Output Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `clickhouse_loom` | 14 | 18 | 0 | **43.8%** | N/A | N/A | N/A | 346,708 | 20,315 | 6.12 |

## Separate Calibration & Smoke Tasks

- **`fa-dedup-key` (dev):** `clickhouse_loom`=0/1
- **`ts-dedup-order` (smoke):** `clickhouse_loom`=1/1

## Separate Anchored Freshness Verification (Paired Fresh / Comment / Stale Edits)

| Arm | Fresh Recalled | Comment-Only Kept | Stale Advice Injected (Lower is Better) |
| --- | --- | --- | --- |
| `append_only_notes` | ✅ | ✅ | 🔴 YES (harm) |
| `raw_fts_transcripts` | ✅ | ✅ | 🔴 YES (harm) |
| `specmem_fresh` | ✅ | ✅ | ✅ 0% (withheld) |
