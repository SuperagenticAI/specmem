# SpecMem `1.0.0b2` — Exploratory Competitive Benchmark Retrospective (B1–B4)

> **Summary Statement (B5 Independently Audited):**
> In one exploratory evaluation of **SpecMem `1.0.0b2`** using our adaptation of 32 public `agent-memory-bench` tasks and `qwen3-coder-flash`, the harness recorded **17/32 (53.1%)** successful tasks with SpecMem and **10/32 (31.2%)** without memory (+7 improved, 0 regressed). Hosted Supermemory recorded 21/32 (65.6%) and local `claude-mem` recorded 17/32 (53.1%). We used a maximum of 2,400 characters for the rendered memory block (~600 estimated tokens). These results describe one configuration and one run per task; generated patches were not retained for replay.
>
> **Version & Scope Note:** All raw observations below were executed against the frozen PyPI **`specmem==1.0.0b2`** wheel (SHA-256 `3d7c8d80f2c5b51bc3adbe7fafdb0a888ef54417a5d73c4f7fd5075c50a073ad`, isolated `python -IB`). **`SpecMem 1.0.0`** fixes the non-deterministic UUID tie-breaking discovered during the B5 audit (see B3 below); historical `1.0.0b2` numbers are preserved separately here and never misattributed to `1.0.0`. Reproduction instructions are in [benchmarks/REPRODUCE.md](../REPRODUCE.md).

---

## 1. B2 — Exploratory Live Coding Adaptation (`agent-memory-bench`, 32 Public Tasks)

*Single-run exploratory adaptation (`qwen3-coder-flash`, `temperature=0.0`, 10 distractors placed before relevant history windows, max 2,400 rendered chars / ~600 est. tokens, one pre-task retrieval, no file anchors, 0 recorded infra errors or timeouts across 238 cells).*

| Configuration | Deployment | Passed / 32 ↑ | Pass Rate ↑ | Wins / Losses vs OFF | Mean Recorded Wall (s) | Token Usage Recorded |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| **`Supermemory`** (real API) | Cloud · LLM + Semantic | **21 / 32** | **65.6%** | +11 / 0 | 23.08 | 337,437 in / 21,140 out |
| **`SpecMem 1.0.0b2`** | **Local memory · no separate memory LLM** | **17 / 32** | **53.1%** | **+7 / 0** | **14.06** | *unknown (redacted in batch 1)* |
| **`claude-mem`** (`17.18.0`) | Local · Bun HTTP worker | 17 / 32 | 53.1% | +7 / 0 | 14.46 | 325,393 in / 20,714 out |
| **`Mem0`** (`infer=False`, Qdrant + MiniLM) | Local · Qdrant + Embeddings | 15 / 32 | 46.9% | +5 / 0 | 14.16 | *unknown (redacted in batch 1)* |
| **`ClickHouse Loom`** (`v1.4.2`) | Local Docker · ClickHouse + `bge-small` | 14 / 32 | 43.8% | +5 / -1 | 15.24 | 346,708 in / 20,315 out |
| **`Membrick`** (Rust pkg) | Local · Rust | 14 / 32 | 43.8% | +9 / -5 | 15.07 | *unknown (redacted in batch 1)* |
| `memory_off` (control) | None | 10 / 32 | 31.2% | — | 14.45 | *unknown (redacted in batch 1)* |

**Disclosures:**
- Combined across three execution batches sharing one `memory_off` baseline (`b2-real-competitors-v1/`, `b2-claude-mem-v1/`, `b2-loom-v1/`). Two development/smoke tasks (`fa-dedup-key`, `ts-dedup-order`) are excluded from the 32-task table.
- Prior internal runs (`b2-amb-qwen-v1/`, `b2-amb-qwen-v2/` on `qwen-plus`, which had 39 infra errors in 136 cells) exercised these same public tasks.
- Token accounting in the first 136 cells was accidentally redacted by a `"token"` key regex before `scoring.py` was fixed; those cells are reported as `unknown`, never `0`.
- Two-sided exact paired test for SpecMem vs OFF gives `p = 0.0156` unadjusted (`p = 0.0938` Bonferroni-adjusted across 6 comparisons) — descriptive only, not a statistical ranking proof.

---

## 2. B3 — Offline Cross-Session File Overlap (`SWEContextBench Lite`, 99 Public Issues)

*Offline substring overlap against changed file paths across 99 public issues and 300 past-experience trajectory summaries (`12ad6ab14e18e9378e1e293c9edbc3f7ce43d27b`, 2,400-char budget). Does not measure issue resolution.*

| Arm | Deployment | Gold-File Overlap ↑ | Module Substring ↑ | Mean Est. Tokens | p95 ms |
| --- | --- | ---: | ---: | ---: | ---: |
| **`raw_fts_transcripts`** (internal SQLite FTS) | Local baseline | **67 / 99 (67.7%)** | 97.0% | 600 | 1.1 |
| **`ClickHouse Loom`** (`v1.4.2`) | Local Docker · ClickHouse + `bge-small` | 65 / 99 (65.7%) | 97.0% | 600 | 123.3 |
| **`SpecMem 1.0.0b2`** *(variable: 56–60 in 7 repeats)* | Local · Zero deps | 61 / 99 (61.6%) *(56–61)* | 90.9% | 477 | 24.8 |
| **`Membrick`** (Rust pkg) | Local · Rust | 60 / 99 (60.6%) | 97.0% | 456 | 563.0 |
| **`Mem0`** (`infer=False`, Qdrant + MiniLM) | Local · Qdrant + Embeddings | 59 / 99 (59.6%) | 98.0% | 600 | 8.9 |
| **`claude-mem`** (`17.18.0`) | Local · Bun HTTP worker | 49 / 99 (49.5%) | 97.0% | 600 | 20.1 |
| `append_only_notes` | Local baseline | 1 / 99 (1.0%) | 51.5% | 600 | 0.07 |
| `memory_off` | None | 0 / 99 (0.0%) | 0.0% | 0 | 0.00 |

**Disclosures:**
- The simple internal SQLite FTS baseline (`67/99`) outperformed every evaluated product on this retrieval overlap metric.
- Independent B5 verification discovered that `SpecMem 1.0.0b2` scored `61/99` originally and varied between `56/99` and `60/99` across 7 independent repeats (`59, 60, 60, 59` on Python 3.13; `56, 59, 60` on Python 3.12) due to random UUID `record_id` tie-breaking before RRF. This is fixed in **`SpecMem 1.0.0`** (`tests/test_deterministic_ranking.py`).
- Twelve issue prompts already mention a target path, and 40 full queries exceed 1,500 chars (where some adapters truncate).

Six configurations have only summary-level mean token estimates because 594 per-issue counts were redacted.

Reports: [b3-real-competitors-v1/REPORT.md](b3-real-competitors-v1/REPORT.md) · [b3-loom-v1/REPORT.md](b3-loom-v1/REPORT.md) · [b3-claude-mem-v1/REPORT.md](b3-claude-mem-v1/REPORT.md)

---

## 3. B1 — Synthetic Git-Aware Withholding & Regression Checks (80 Synthetic Cases)

*Synthetic 8-template suite (10 variations each) testing live working-tree staleness withholding, task/repo scoping, and same-source deletion suppression. Not a general product security benchmark.*

### SpecMem `1.0.0b2` Verified Local Regression Results (Independently Reproduced 400/400)
- **Stale API signature marker withheld:** `10 / 10` (`0%` stale marker returned)
- **Stale security signature marker withheld:** `10 / 10` (`0%` stale marker returned)
- **Task-scope marker withheld in sibling task:** `10 / 10` (`0%` task leak)
- **Cross-repo marker withheld:** `10 / 10` (`0%` cross-repo leak)
- **Forgotten source re-ingest suppressed:** `10 / 10` (`0%` replay)
- **Useful current marker retained:** `10 / 10` (`100%`)
- **Comment-only edit retained:** `10 / 10` (`100%`)
- **Unrelated-query abstention:** **`0 / 10` (`0%`)** *(SpecMem returned non-empty context on all 10 unrelated synthetic queries; disclosed explicitly)*

### External Adapter Caveat (Competitive B1 Leaderboard Withdrawn)
- Most external memory systems accept plain text without a live local Git checkout invalidation path, so stale working-tree checks test a SpecMem-specific capability rather than general retrieval quality.
- In addition, the B5 audit found that `SupermemoryAdapter`, `ClaudeMemAdapter`, and `ClickHouseLoomAdapter` rotated backend namespaces on `reset()` without persisting the namespace ID for sibling task-B handles, invalidating their historical `task_leak` isolation counts. That adapter bug is now fixed in `benchmarks/suite/real_competitors.py`, and the historical competitive B1 safety leaderboard is withdrawn rather than presented as a cross-product safety ranking.

Reports: [b1-real-competitors-v1/REPORT.md](b1-real-competitors-v1/REPORT.md) · [b1-loom-v1/REPORT.md](b1-loom-v1/REPORT.md) · [b1-claude-mem-v1/REPORT.md](b1-claude-mem-v1/REPORT.md) · [b1-hindsight-v1/REPORT.md](b1-hindsight-v1/REPORT.md) · [b1-supermemory-v1/REPORT.md](b1-supermemory-v1/REPORT.md)

---

## 4. B4 — Synthetic `VibeMemBench` Plugin Contract & Isolation Smoke Test

- **What was tested:** Official upstream `MemorySystem` interface conformance (`faf754671f5b850e1b4d1ff870db37a6a2480df6`) plus 60 synthetic observations (30 targets + 15 distractors + cross-scope check) against upstream's `EchoMemorySystem` demo.
- **Result:** Contract passed; SpecMem `30/30` top-1/top-3, `0/30` cross-scope returns (vs `30/30` cross-scope on the Echo demo), `0.68 ms` p95.
- **Disclosure:** This is a **synthetic plugin smoke test**, not an official VibeMemBench dataset score (the upstream `test.parquet` file was hash-verified only, not evaluated end-to-end).
- Report: [b4-vibemem-v1/REPORT.md](b4-vibemem-v1/REPORT.md)
