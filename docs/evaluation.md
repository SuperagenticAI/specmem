# Evaluation & Competitive Benchmarks

SpecMem evaluates coding-agent memory on **live repository code changes, executable tasks, and reproducible offline checks** rather than chat-recall leaderboards.

> **Audit & Version Note:** The exploratory B1–B4 benchmark runs below were executed against the frozen PyPI **`specmem==1.0.0b2`** wheel (`SHA-256: 3d7c8d80f2c5b51bc3adbe7fafdb0a888ef54417a5d73c4f7fd5075c50a073ad`) and independently audited across all 2,050 raw observations. **`SpecMem 1.0.0`** fixes the non-deterministic UUID tie-breaking discovered during that audit (`tests/test_deterministic_ranking.py`). Full raw traces, summaries, and step-by-step reproduction commands live in [`benchmarks/results/SUMMARY_B1_B4.md`](https://github.com/SuperagenticAI/specmem/blob/main/benchmarks/results/SUMMARY_B1_B4.md) and [`benchmarks/REPRODUCE.md`](https://github.com/SuperagenticAI/specmem/blob/main/benchmarks/REPRODUCE.md).

---

## Exploratory Live Coding Adaptation (`agent-memory-bench`, 32 Public Tasks)

Single-run exploratory adaptation using `qwen3-coder-flash` (`temperature=0.0`, 10 distractors placed before relevant history windows, max 2,400 rendered chars / ~600 estimated tokens, one pre-task retrieval, no file anchors, 0 recorded infrastructure errors or timeouts across 238 cells):

| Configuration | Deployment | Passed / 32 | Pass Rate | Wins / Losses vs OFF | Mean Recorded Wall (s) |
| --- | --- | ---: | ---: | ---: | ---: |
| **Supermemory** (real API) | Cloud · LLM + Semantic | 21 / 32 | 65.6% | +11 / 0 | 23.08 |
| **SpecMem `1.0.0b2`** | **Local · Zero deps · Zero LLM** | **17 / 32** | **53.1%** | **+7 / 0** | **14.06** |
| **claude-mem** (`17.18.0`) | Local · Bun HTTP worker | 17 / 32 | 53.1% | +7 / 0 | 14.46 |
| **Mem0** (`infer=False`, Qdrant + MiniLM) | Local · Qdrant + Embeddings | 15 / 32 | 46.9% | +5 / 0 | 14.16 |
| **ClickHouse Loom** (`v1.4.2`) | Local Docker · ClickHouse + `bge-small` | 14 / 32 | 43.8% | +5 / -1 | 15.24 |
| **Membrick** (Rust pkg) | Local · Rust | 14 / 32 | 43.8% | +9 / -5 | 15.07 |
| Memory disabled (control) | None | 10 / 32 | 31.2% | baseline | 14.45 |

*Scope limits:* One configuration and one run per task; generated patches were not retained for replay; token accounting in the first 136 cells was redacted before a trace-writer fix and is recorded as `unknown` in the full report.

---

## Offline Cross-Session File Overlap (`SWEContextBench Lite`, 99 Public Issues)

Offline substring overlap against changed file paths across 99 public issues and 300 past-experience trajectory summaries (`12ad6ab14e18e9378e1e293c9edbc3f7ce43d27b`, 2,400-char budget; does not measure issue resolution):

| Arm | Gold-File Overlap | Module Substring | Mean Est. Tokens | p95 ms |
| --- | ---: | ---: | ---: | ---: |
| `raw_fts_transcripts` (internal SQLite FTS) | 67 / 99 (67.7%) | 97.0% | 600 | 1.1 |
| **ClickHouse Loom** (`v1.4.2`) | 65 / 99 (65.7%) | 97.0% | 600 | 123.3 |
| **SpecMem `1.0.0b2`** *(variable: 56–61 across 7 repeats)* | 61 / 99 (61.6%) | 90.9% | 477 | 24.8 |
| **Membrick** (Rust pkg) | 60 / 99 (60.6%) | 97.0% | 456 | 563.0 |
| **Mem0** (`infer=False`, Qdrant + MiniLM) | 59 / 99 (59.6%) | 98.0% | 600 | 8.9 |
| **claude-mem** (`17.18.0`) | 49 / 99 (49.5%) | 97.0% | 600 | 20.1 |
| `append_only_notes` | 1 / 99 (1.0%) | 51.5% | 600 | 0.07 |
| `memory_off` | 0 / 99 (0.0%) | 0.0% | 0 | 0.00 |

*Note:* The simple internal SQLite FTS baseline outperformed every evaluated product on this overlap metric. In `SpecMem 1.0.0`, deterministic tie-breaking eliminates the 56–61 run-to-run variability observed in `1.0.0b2` (verified identically across 4 independent repeats).

---

## Synthetic Git-Aware Withholding & Plugin Smoke Checks

- **B1 Synthetic Git-Aware Withholding (SpecMem `1.0.0b2`, 80 synthetic cases):** Withheld `10/10` stale API signature markers, `10/10` stale security signature markers, `10/10` cross-task markers, `10/10` cross-repo markers, and `10/10` forgotten-source replays; retained `10/10` useful current markers and `10/10` comment-only edits; abstained on `0/10` unrelated synthetic queries.
- **B4 Synthetic `VibeMemBench` Plugin Smoke Test:** Official `MemorySystem` contract passed (`faf754671f5b850e1b4d1ff870db37a6a2480df6`), `30/30` synthetic top-1/top-3, `0/30` cross-scope returns (vs `30/30` on upstream's Echo demo), `0.68 ms` p95. This is a synthetic plugin smoke test, not an official VibeMemBench dataset score.

---

## Design Comparison

| System | Relevant published behavior | SpecMem decision |
| --- | --- | --- |
| [ClickHouse Loom](https://github.com/ClickHouse/loom) | Server-backed ClickHouse + code/symbol memory and erasure tombstones. | Pure local SQLite + live Git/AST verification at recall time with zero server ops. |
| [claude-mem](https://github.com/thedotmack/claude-mem) | Local Bun worker + SQLite + progressive hook-based capture. | Explicit, inspectable records with live working-tree freshness and zero background daemon. |
| [Mem0](https://docs.mem0.ai/core-concepts/how-it-works) | User, agent, and run scope with vector retrieval. | Stable agent scope, session provenance, exact path/symbol matches before lexical ranking. |
| [Membrick](https://github.com/RooAGI/Membrick) | Current-state retrieval for coding assistants. | Re-evaluate the live Git worktree before returning anchored advice; withhold stale text. |
| [Harness Router MeMoon](https://harnessrouter.ai/memory) | Hosted cross-harness graph memory *(excluded from benchmarking per ToS §4.4)*. | Local-first, repo-scoped SQLite with explicit owner control and zero cloud upload. |

---

## Reproducing Locally

Run the full unit and deterministic-ranking test suite:

```sh
uv run --with-editable . --with pytest pytest -q
```

To reproduce the B1–B4 competitive benchmarks (including Docker Compose for ClickHouse Loom and Hindsight), follow [`benchmarks/REPRODUCE.md`](https://github.com/SuperagenticAI/specmem/blob/main/benchmarks/REPRODUCE.md).
