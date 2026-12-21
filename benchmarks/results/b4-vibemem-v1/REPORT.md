> **Historical output.** Synthetic interface smoke test only. No official dataset score was measured. See the [audited summary](../SUMMARY_B1_B4.md) and [current reproduction guide](../../REPRODUCE.md).

# SpecMem `1.0.0b2` — B4 `VibeMemBench` Plugin Conformance & Retrieval Report

> **Disclosure:** Official `VibeMemBench` `MemorySystem` plugin (`benchmarks/suite/vibemem_specmem.py`) conformance & paired retrieval evaluation (`specmem==1.0.0b2` vs upstream `EchoMemorySystem`) with pinned Hugging Face `test.parquet` verification (`11164976`). Distinct from full 111-target Docker SWE-rebench agent execution.

- **Contract Conformance (`user_id` isolation, temporal order, `add`/`search`/`count`):** ✅ PASSED
- **Pinned `test.parquet` verified:** `22238743ca143276e3ff4616f569b3921c42945bfee1a6aa8fa376a02feebb98` (1,104,552 bytes)

| MemorySystem | Top-1 Retrieval ↑ | Top-3 Retrieval ↑ | Cross-Scope Leak ↓ | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| `echo_demo_jaccard` | **100.0%** | **100.0%** | 100.0% | 0.01 | 0.01 |
| `specmem_1_0_0b2` | **100.0%** | **100.0%** | 0.0% | 0.59 | 0.68 |
