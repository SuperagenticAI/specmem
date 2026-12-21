> **Historical output.** This tests file-path substring overlap only. Beta results varied across repeated runs. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B3 `SWEContextBench Lite` Cross-Session Retrieval Report

> **Disclosure:** Offline cross-session retrieval & patch-file localization over all **99 real SWE-ContextBench Lite issues** and **300 real past-experience trajectories** (`12ad6ab`, isolated PyPI `specmem==1.0.0b2`, `equal_600` budget, zero gold patch leakage). Distinct from full Docker SWE-bench patch execution.

| Arm | Gold-File Hit Rate ↑ | Module Hit Rate ↑ | Repo Match Rate ↑ | Mean Tokens | p50 ms | p95 ms | Disk KB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `clickhouse_loom` | **65.7%** (65/99) | 97.0% (96/99) | 99.0% (98/99) | 600 | 104.10 | 123.34 | 0 |
