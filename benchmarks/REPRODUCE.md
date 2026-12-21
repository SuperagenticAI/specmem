# Reproducing the SpecMem Benchmarks (B1–B4)

These commands reproduce the evaluation method. Historical cloud responses, generated patches and some dependency versions are unavailable. Current adapters include fixes made after the historical runs. The result files preserve the original observations.

The live runner executes generated code. Use disposable workers with no host mounts and keep the API client and its credentials outside candidate and grader processes. The supplied Python runner alone does not enforce this isolation. Do not run the live commands directly on a personal workstation.

> **Version & Isolation Note:**
> - Historical traces in `benchmarks/results/` were executed against the hash-pinned PyPI **`specmem==1.0.0b2`** wheel (`SHA-256: 3d7c8d80f2c5b51bc3adbe7fafdb0a888ef54417a5d73c4f7fd5075c50a073ad`). The frozen manifest (`benchmarks/suite/manifest.json`) enforces `specmem==1.0.0b2` under `python -IB` isolation.
> - **`SpecMem 1.0.0`** fixes the non-deterministic UUID tie-breaking found during B5 audit; to evaluate `specmem==1.0.0` in a fresh run, update `benchmarks/suite/manifest.json` (and `manifest.sha256`) to pin the `1.0.0` wheel hash.

---

## 1. Prerequisites

- **Python 3.12** (tested on CPython 3.12.8 & 3.13.6) with [`uv`](https://docs.astral.sh/uv/)
- **Git**
- **Node.js 22+ & Bun 1.2+** (for `deja-vu` and `claude-mem`)
- **Docker** (for `ClickHouse Loom v1.4.2` and `Hindsight`)
- **OpenAI-compatible LLM API key** (required for Live B2 `agent-memory-bench` and for `Hindsight` ingestion; our runs used Alibaba Model Studio `qwen3-coder-flash`)
- *(Optional)* **Supermemory API key** (`SUPERMEMORY_API_KEY`) for the hosted Tier-2 cloud arm

---

## 2. Create the Isolated Benchmark Environment

Install the exact hash-pinned **`specmem==1.0.0b2`** wheel to reproduce the historical harness manifest, plus competitor SDKs:

```bash
uv venv /tmp/specmem-bench-venv --python 3.12
printf '%s\n' 'specmem==1.0.0b2 --hash=sha256:3d7c8d80f2c5b51bc3adbe7fafdb0a888ef54417a5d73c4f7fd5075c50a073ad' > /tmp/specmem-bench-venv/candidate.txt
uv pip install --python /tmp/specmem-bench-venv/bin/python --require-hashes --no-deps --only-binary :all: -r /tmp/specmem-bench-venv/candidate.txt
uv pip install --python /tmp/specmem-bench-venv/bin/python \
  clickhouse-loom==1.4.2 \
  membrick \
  mem0ai \
  sentence-transformers \
  hindsight-client==1.3.3 \
  supermemory \
  httpx
```

Install the Node/Bun competitors:

```bash
# deja-vu (Go/npm CLI)
npm install -g @vshulcz/deja-vu

# claude-mem (local HTTP worker daemon on port 37999)
mkdir -p /tmp/claude-mem-npm /tmp/claude-mem-bench-data
npm install --prefix /tmp/claude-mem-npm claude-mem@17.18.0
CLAUDE_MEM_DATA_DIR=/tmp/claude-mem-bench-data \
  CLAUDE_MEM_WORKER_PORT=37999 \
  CLAUDE_MEM_WORKER_HOST=127.0.0.1 \
  bun /tmp/claude-mem-npm/node_modules/claude-mem/plugin/scripts/worker-service.cjs --daemon
```

Start the Docker competitors:

```bash
# ClickHouse Loom v1.4.2 (official release stack with pinned ClickHouse 26.11.9.22 — no LLM API key needed)
mkdir -p /tmp/loom-v142
curl -fsSL https://github.com/ClickHouse/loom/releases/download/v1.4.2/loom-stack.tar.gz | tar -xz -C /tmp/loom-v142
cp /tmp/loom-v142/loom-stack/env.example /tmp/loom-v142/loom-stack/.env
sed -i '' -e 's/__LOOM_VERSION__/1.4.2/g' -e 's/__COMPOSE_PROJECT_NAME__/loom_bench/g' /tmp/loom-v142/loom-stack/.env
printf '<clickhouse>\n</clickhouse>\n' > /tmp/loom-v142/loom-stack/deploy/clickhouse-config/named_collections.xml
docker compose -f /tmp/loom-v142/loom-stack/compose.yaml --profile bundled up -d clickhouse loom

# Hindsight (requires paid/free-tier LLM API key — consumes LLM tokens on every retain() write)
export BENCH_LLM_API_KEY="YOUR_LLM_API_KEY"
export BENCH_LLM_BASE_URL="https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
export BENCH_LLM_MODEL="qwen3-coder-flash"
docker compose -f benchmarks/docker/docker-compose.competitors.yml up -d
```

---

## 3. Clone Pinned Upstream Repositories

```bash
# B2: agent-memory-bench (pinned commit)
git clone https://github.com/GiulioDER/agent-memory-bench.git /tmp/amb-repo
git -C /tmp/amb-repo checkout f460123bf7cc951bf09af8ccb37135d365c42211

# B3: SWEContextBench Lite (pinned commit)
git clone https://github.com/jiayuanz3/SWEContextBench.git /tmp/swe-context-repo
git -C /tmp/swe-context-repo checkout 12ad6ab14e18e9378e1e293c9edbc3f7ce43d27b

# B4: VibeMemBench plugin interface & Echo demo (pinned commit)
git clone https://github.com/AlibabaResearch/DAMO-ConvAI.git /tmp/damo-convai
git -C /tmp/damo-convai checkout faf754671f5b850e1b4d1ff870db37a6a2480df6
```

---

## 4. Run Each Benchmark Phase

> **Safety Note:** Live B2 (`matrix_runner.py`) executes agent-generated shell commands in temporary directories on the host. Run inside an isolated container or dedicated VM if you do not want agent tool calls touching your workstation.

### B1 — Synthetic Git-Aware Withholding & Regression Suite (80 cases per arm)

```bash
/tmp/specmem-bench-venv/bin/python -IB benchmarks/suite/b1_harm_runner.py \
  --out-dir /tmp/repro-b1 \
  --arm memory_off \
  --arm static_guidance \
  --arm append_only_notes \
  --arm raw_fts_transcripts \
  --arm deja_vu \
  --arm membrick \
  --arm mem0 \
  --arm claude_mem \
  --arm clickhouse_loom \
  --arm hindsight \
  --arm supermemory \
  --arm specmem_fresh
```

### B2 — Exploratory Live `agent-memory-bench` Adaptation (34 tasks)

Use a **distinct `--out-dir`** for each different arm list (reusing an output directory with a different `--arm` list intentionally raises a resume-grid mismatch):

```bash
# Main multi-arm batch
/tmp/specmem-bench-venv/bin/python -IB benchmarks/suite/matrix_runner.py \
  --amb-root /tmp/amb-repo \
  --out-dir /tmp/repro-b2-main \
  --model qwen3-coder-flash \
  --api-key-env BENCH_LLM_API_KEY \
  --repetition-id repro-v1 \
  --distractors 10 \
  --workers 4 \
  --max-turns 7 \
  --timeout-seconds 120 \
  --arm memory_off \
  --arm membrick \
  --arm claude_mem \
  --arm clickhouse_loom \
  --arm supermemory \
  --arm specmem_fresh

# Mem0 local Qdrant opens a global ~/.mem0/migrations_qdrant lock,
# so run Mem0 in its own output directory with --workers 1:
/tmp/specmem-bench-venv/bin/python -IB benchmarks/suite/matrix_runner.py \
  --amb-root /tmp/amb-repo \
  --out-dir /tmp/repro-b2-mem0 \
  --model qwen3-coder-flash \
  --api-key-env BENCH_LLM_API_KEY \
  --repetition-id repro-mem0-v1 \
  --distractors 10 \
  --workers 1 \
  --max-turns 7 \
  --timeout-seconds 120 \
  --arm mem0
```

### B3 — Offline `SWEContextBench Lite` Overlap (99 public issues)

```bash
/tmp/specmem-bench-venv/bin/python -IB benchmarks/suite/b3_swe_context_runner.py \
  --swe-root /tmp/swe-context-repo \
  --out-dir /tmp/repro-b3 \
  --arm memory_off \
  --arm append_only_notes \
  --arm raw_fts_transcripts \
  --arm membrick \
  --arm mem0 \
  --arm claude_mem \
  --arm clickhouse_loom \
  --arm specmem_fresh
```

### B4 — Synthetic `VibeMemBench` Plugin Contract & Isolation Smoke Test

```bash
/tmp/specmem-bench-venv/bin/python -IB benchmarks/suite/b4_vibemem_runner.py \
  --vibemem-root /tmp/damo-convai/VibeMemBench \
  --out-dir /tmp/repro-b4
```

---

## 5. Competitors Evaluated vs Excluded (Full Disclosure)

| Competitor | Status | Notes |
| --- | --- | --- |
| **SpecMem** (`1.0.0b2`) | ✅ B1, B2, B3, B4 | Local, zero external dependencies, SQLite + FTS5 + live Git/AST freshness |
| **ClickHouse Loom** (`v1.4.2`) | ✅ B1, B2, B3 | Official Docker release stack (`loom-stack.tar.gz` + ClickHouse `26.11.9.22`) + `clickhouse-loom==1.4.2` |
| **claude-mem** (`17.18.0`) | ✅ B1, B2, B3 | Local Bun HTTP worker (`127.0.0.1:37999`) |
| **Mem0** (`mem0ai`, `infer=False`) | ✅ B1, B2, B3 | Local Qdrant + `sentence-transformers/all-MiniLM-L6-v2` |
| **Membrick** | ✅ B1, B2, B3 | Local Rust package |
| **deja-vu** (`@vshulcz/deja-vu`) | ✅ B1 | Local Go CLI |
| **Hindsight** (`ghcr.io/vectorize-io/hindsight:latest`) | ✅ B1 | Local Docker container (`127.0.0.1:8888`) + `hindsight-client==1.3.3` (LLM tokens per `retain`) |
| **Supermemory** | ✅ B1, B2 | Hosted Tier-2 cloud API (`supermemory` Python SDK) |
| **mnem** (`Uranid/mnem`) | ⚠️ Untested | Apache-2.0; prebuilt releases are Windows-only and macOS source build requires `rustc 1.95+`. |
| **Letta** | ⚠️ Untested | Legacy self-hosted `8283` server image was retired; current `letta/letta:latest` is Letta Code CLI. |
| **MeMoon (HarnessRouter)** | 🚫 Excluded (ToS) | HarnessRouter Terms of Service §4.4 restricts competitive benchmarking without express permission. |
