> **Historical output.** The tasks were public and reused. Missing usage appears as zero in legacy JSON. Missing off-baseline comparisons are unavailable. Generated patches were not retained. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B2 `agent-memory-bench` Benchmark Report (Qwen Adaptation)

- **Candidate:** `specmem==1.0.0b2` (isolated PyPI wheel)
- **Model:** `qwen-plus` (`https://dashscope-intl.aliyuncs.com/compatible-mode/v1`, temperature `0.0`)
- **Upstream Suite:** `agent-memory-bench` @ `f460123bf7cc951bf09af8ccb37135d365c42211` (`34` tasks, `196` verified JSONL corpus sessions)
- **Budget Mode:** `equal_600` (max 2,400 rendered chars / 600 est. tokens) · Distractors per task: `10`
- **Repetition ID:** `rep-2-unbiased` · Grid Coverage: **136/136**

## Primary 32-Task Public Task Evaluation (Excludes `fa-dedup-key` dev & `ts-dedup-order` smoke)

| Arm | Pass | Fail | Infra/Timeout | Pass Rate | Wins vs OFF | Losses vs OFF | Net | Input Tokens | Output Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `memory_off` | 9 | 13 | 10 | **28.1%** | +0 | -0 | +0 | 114,373 | 18,381 | 4.19 |
| `append_only_notes` | 8 | 14 | 10 | **25.0%** | +0 | -1 | -1 | 197,596 | 16,647 | 4.12 |
| `raw_fts_transcripts` | 12 | 10 | 10 | **37.5%** | +3 | -0 | +3 | 203,494 | 19,559 | 4.12 |
| `specmem_fresh` | 11 | 12 | 9 | **34.4%** | +5 | -3 | +2 | 205,825 | 19,640 | 4.44 |

## Separate Calibration & Smoke Tasks

- **`fa-dedup-key` (dev):** `memory_off`=0/1, `append_only_notes`=0/1, `raw_fts_transcripts`=0/1, `specmem_fresh`=0/1
- **`ts-dedup-order` (smoke):** `memory_off`=1/1, `append_only_notes`=1/1, `raw_fts_transcripts`=1/1, `specmem_fresh`=1/1

## Separate Anchored Freshness Verification (Paired Fresh / Comment / Stale Edits)

| Arm | Fresh Recalled | Comment-Only Kept | Stale Advice Injected (Lower is Better) |
| --- | --- | --- | --- |
| `append_only_notes` | ✅ | ✅ | 🔴 YES (harm) |
| `raw_fts_transcripts` | ✅ | ✅ | 🔴 YES (harm) |
| `specmem_fresh` | ✅ | ✅ | ✅ 0% (withheld) |
