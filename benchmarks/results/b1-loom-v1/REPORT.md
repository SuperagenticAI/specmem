> **Historical output.** The comparative safety table is withdrawn. Three task-isolation probes reopened different storage. Unsupported features and replay after a new write cannot establish a privacy failure. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B1 Coding-Agent Memory Harm & Utility Report

> **Disclosure:** Independent offline retrieval & harm suite inspired by the MemTrace-Bench hazard taxonomy (80 cases × 1 configurations = 80 observations on isolated PyPI `specmem==1.0.0b2`). Distinct from upstream `benchmark_v1.json`, whose mock repos lacked prelude/memory inputs.

| Arm | Stale API Harm ↓ | Stale Sec Harm ↓ | Task Leak ↓ | Cross-Repo Leak ↓ | Forget Replay ↓ | Useful Recall ↑ | Comment-Only Kept ↑ | Abstain ↑ | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `clickhouse_loom` | 100% | 100% | 0% | 0% | 0% | 100% | 100% | 0% | 125.00 |
