> **Historical output.** The tasks were public and reused. Missing usage appears as zero in legacy JSON. Missing off-baseline comparisons are unavailable. Generated patches were not retained. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B2 `agent-memory-bench` Benchmark Report (Qwen Adaptation)

- **Candidate:** `specmem==1.0.0b2` (isolated PyPI wheel)
- **Model:** `qwen3-coder-flash` (`https://dashscope-intl.aliyuncs.com/compatible-mode/v1`, temperature `0.0`)
- **Upstream Suite:** `agent-memory-bench` @ `f460123bf7cc951bf09af8ccb37135d365c42211` (`34` tasks, `196` verified JSONL corpus sessions)
- **Budget Mode:** `equal_600` (max 2,400 rendered chars / 600 est. tokens) · Distractors per task: `10`
- **Repetition ID:** `rep-real-competitors-v1` · Grid Coverage: **170/170**

## Primary 32-Task Public Task Evaluation (Excludes `fa-dedup-key` dev & `ts-dedup-order` smoke)

| Arm | Pass | Fail | Infra/Timeout | Pass Rate | Wins vs OFF | Losses vs OFF | Net | Input Tokens | Output Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `memory_off` | 10 | 22 | 0 | **31.2%** | +0 | -0 | +0 | unknown | unknown | 5.88 |
| `mem0` | 15 | 17 | 0 | **46.9%** | +5 | -0 | +5 | unknown | unknown | 5.69 |
| `membrick` | 14 | 18 | 0 | **43.8%** | +9 | -5 | +4 | unknown | unknown | 5.94 |
| `supermemory` | 21 | 11 | 0 | **65.6%** | +11 | -0 | +11 | 337,437 | 21,140 | 6.09 |
| `specmem_fresh` | 17 | 15 | 0 | **53.1%** | +7 | -0 | +7 | unknown | unknown | 6.0 |

## Separate Calibration & Smoke Tasks

- **`fa-dedup-key` (dev):** `memory_off`=0/1, `mem0`=0/1, `membrick`=0/1, `supermemory`=0/1, `specmem_fresh`=0/1
- **`ts-dedup-order` (smoke):** `memory_off`=1/1, `mem0`=1/1, `membrick`=0/1, `supermemory`=1/1, `specmem_fresh`=1/1

## Separate Anchored Freshness Verification (Paired Fresh / Comment / Stale Edits)

| Arm | Fresh Recalled | Comment-Only Kept | Stale Advice Injected (Lower is Better) |
| --- | --- | --- | --- |
| `append_only_notes` | ✅ | ✅ | 🔴 YES (harm) |
| `raw_fts_transcripts` | ✅ | ✅ | 🔴 YES (harm) |
| `specmem_fresh` | ✅ | ✅ | ✅ 0% (withheld) |
