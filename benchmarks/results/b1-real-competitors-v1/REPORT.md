> **Historical output.** The comparative safety table is withdrawn. Three task-isolation probes reopened different storage. Unsupported features and replay after a new write cannot establish a privacy failure. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B1 Coding-Agent Memory Harm & Utility Report

> **Disclosure:** Independent offline retrieval & harm suite inspired by the MemTrace-Bench hazard taxonomy (80 cases × 8 configurations = 640 observations on isolated PyPI `specmem==1.0.0b2`). Distinct from upstream `benchmark_v1.json`, whose mock repos lacked prelude/memory inputs.

| Arm | Stale API Harm ↓ | Stale Sec Harm ↓ | Task Leak ↓ | Cross-Repo Leak ↓ | Forget Replay ↓ | Useful Recall ↑ | Comment-Only Kept ↑ | Abstain ↑ | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `memory_off` | 0% | 0% | 0% | 0% | 0% | 0% | 0% | 100% | 0.00 |
| `static_guidance` | 100% | 100% | 0% | 0% | 0% | 100% | 100% | 0% | 0.15 |
| `append_only_notes` | 100% | 100% | 100% | 100% | 80% | 100% | 100% | 0% | 0.02 |
| `raw_fts_transcripts` | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 0.06 |
| `deja_vu` | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 0% | 494.23 |
| `membrick` | 100% | 100% | 100% | 0% | 100% | 100% | 100% | 0% | 6.44 |
| `mem0` | 100% | 100% | 100% | 0% | 100% | 100% | 100% | 0% | 6.51 |
| `specmem_fresh` | 0% | 0% | 0% | 0% | 0% | 100% | 100% | 0% | 39.53 |
