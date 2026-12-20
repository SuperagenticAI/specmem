# Measuring memory on code changes

## Design comparison

| System | Relevant published behavior | SpecMem decision |
| --- | --- | --- |
| [Harness Router MeMoon](https://harnessrouter.ai/memory) | Per-memory grants, recall before answering, cross-harness writes, graph facts with history, source attribution and corrections. | Scope by repository and agent. Attach file hashes, symbols and session IDs. Keep corrections inspectable. Allow owner-controlled local removal. |
| [Mem0](https://docs.mem0.ai/core-concepts/how-it-works) | User, agent and run scope and multiple ranking signals. | Use stable agent scope across turns and preserve session provenance. Add exact path and symbol matches before token ranking. |
| [Membrick](https://github.com/RooAGI/Membrick) | Current-state retrieval for coding assistants. | Re-evaluate the live worktree before using anchored advice. Withhold stale or uncertain text from the agent. |
| [CocoIndex Code](https://cocoindex.io/cocoindex-code/) | Incremental syntax-aware indexing and local embedding search. | Read tracked working files on demand. Evaluate changed-symbol indexing only if scan latency or coverage warrants it. |
| [Aider](https://aider.chat/2023/10/22/repomap.html) | Definition and reference graphs produce a compact repository map. | Bound snippets and prefer definitions. Measure graph expansion on multi-file fixes before adding it. |
| [Serena](https://github.com/oraios/serena) | Language-server symbol and reference tools. | Compare definition hints against real language-server lookups on aliases and overloads. |
| [OpenBot](https://openbot.run/) | Persistent workspaces across provider changes. | Keep provider identity in evidence. A provider switch does not change an agent's memory scope. |

These are design comparisons from public materials. No competitor was run. MeMoon reports 97.4 on LongMemEval, 96.66 on LoCoMo and 74.96 on BEAM 10M. Those results are vendor-reported chat-memory benchmarks and do not measure whether a coding patch passes repository tests. SpecMem explicitly avoids marketing chat-memory leaderboards as proof for coding agents. Run `python benchmarks/memtrace_eval.py` to measure coding harm rates (stale API/security injection, comment-only false-stale rate, task-local-to-policy leaks, contradiction coexistence, forget replay, cross-repo leaks), anchored recall latency, MCP schema token footprint, and warm incremental SQLite graph latency.

## Local smoke replay

Install the wheel and run `python benchmarks/replay.py`. The fixture reopens a database, tests exact identifiers, queries two owners and changes an anchored file. Timings exclude setup. It does not evaluate generated code. Run `python -m unittest discover -s tests` for safety and lifecycle checks.

Run `python benchmarks/code_replay.py` after installation for 50 synthetic definition lookups with competing call sites, a same-size edit, deletion and a negative control. For the competitive study, separate memory only, live code only, both together and both with optional vectors. Compare against ordinary Git grep with equal output budgets. Include checkout switches and files outside the scan budget. Count false positives on stale API names and the number of embedding calls.

## Preregister before a competitive run

Use [VibeMemBench](https://arxiv.org/abs/2609.23570) and [agent-memory-bench](https://github.com/GiulioDER/agent-memory-bench) as starting points. VibeMemBench deliberately selects tasks where injected history helps in a reference setting. Include a second unfiltered set and tasks where memory should abstain. Report each separately.

1. Freeze a manifest with task IDs, repository commits, prior session cutoffs, tool versions, budgets, eligible tests and task exclusions. Keep answers and hidden tests out of indexing. Split tuning and evaluation by repository. Save a hash of the manifest before running.
2. Run matched trials with no memory, native CLI defaults, a simple per-repository text file, SpecMem and independently configured alternatives. Include MeMoon only with access and permission. Hold model, harness, checkout, history, tool access and token budget constant. Record vendor memory settings and provider versions. Reset stores between tasks. Report integrated and isolated configurations separately.
3. Use executable tests and regression checks as the primary end point. Count timeouts, refusals and infrastructure errors separately. Repeat with multiple seeds, randomize order and publish paired confidence intervals clustered by repository.
4. Include cross-session fixes, long gaps, branches, changed APIs, multilingual identifiers, renamed files, paraphrases, poisoned imports, contradictory advice and no-answer controls. Report top-k recall, precision, abstention, stale injection, cross-owner exposure, forget replay, prompt tokens, cost, ingestion time, cold/warm p50 and p95 latency, peak memory and disk footprint.
5. Block release on any unauthorized disclosure or replay of suppressed advice. Publish per-task records, hashes, ablations, failures, hardware and commands. Report scoped wins only when independent reruns support them.
