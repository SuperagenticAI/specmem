> **Historical output.** This tests file-path substring overlap only. Beta results varied across repeated runs. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B3 `SWEContextBench Lite` Cross-Session Retrieval Report

> **Disclosure:** Offline cross-session retrieval & patch-file localization over all **99 real SWE-ContextBench Lite issues** and **300 real past-experience trajectories** (`12ad6ab`, isolated PyPI `specmem==1.0.0b2`, `equal_600` budget, zero gold patch leakage). Distinct from full Docker SWE-bench patch execution.

| Arm | Gold-File Hit Rate ↑ | Module Hit Rate ↑ | Repo Match Rate ↑ | Mean Tokens | p50 ms | p95 ms | Disk KB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `memory_off` | **0.0%** (0/99) | 0.0% (0/99) | 0.0% (0/99) | 0 | 0.00 | 0.00 | 0 |
| `append_only_notes` | **1.0%** (1/99) | 51.5% (51/99) | 38.4% (38/99) | 600 | 0.07 | 0.07 | 257 |
| `raw_fts_transcripts` | **67.7%** (67/99) | 97.0% (96/99) | 99.0% (98/99) | 600 | 0.97 | 1.12 | 504 |
| `membrick` | **60.6%** (60/99) | 97.0% (96/99) | 98.0% (97/99) | 456 | 374.87 | 563.00 | 2097 |
| `mem0` | **59.6%** (59/99) | 98.0% (97/99) | 100.0% (99/99) | 600 | 5.34 | 8.91 | 1837 |
| `specmem_fresh` | **61.6%** (61/99) | 90.9% (90/99) | 89.9% (89/99) | 477 | 19.41 | 24.82 | 4472 |
