# LLM Reliability Analytics

Local regression-testing for LLMs with frozen dataset snapshots, attempt-level evidence, and noise-aware run comparisons. Run a dataset against a built-in mock, local Ollama model, or OpenAI-compatible server, inspect every failed attempt and grader trace, compare runs with confidence intervals and paired significance tests, and export reports.

- **Next.js (`client-app/`)** — UI for creating jobs, tracking progress, triaging failures, comparing runs, and downloading reports.
- **FastAPI (`src/`)** — asynchronous job execution, frozen dataset snapshots, comparison statistics, and exports.
- **DuckDB** — local single-file store for jobs, snapshots, runs, attempt results, and grader traces.

> **Local-only trust boundary:** There is no authentication or authorization. Run on loopback (`127.0.0.1`) for trusted local users only.

## Start Locally

Run from the repository root on a POSIX system (Python 3.12+ and the Node/npm toolchain required by `client-app/package-lock.json`). These commands work in **bash and fish** without activating the virtual environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
npm --prefix client-app ci
```

`requirements.lock` is the hash-pinned, tested dependency set (Python 3.12, including the `dev` extra); version ranges live in `pyproject.toml`. Regenerate it with the `uv pip compile` command in its header.

Start **two processes**, each in its own terminal at the repository root:

**Terminal 1 — FastAPI (single worker):**

```bash
env LLM_RELIABILITY_DB_PATH="$PWD/data/reliability.duckdb" .venv/bin/python -m uvicorn llm_reliability_analytics.main:app --app-dir src --host 127.0.0.1 --port 8000 --workers 1
```

If an existing database requires a legacy timezone, stop and follow the [migration procedure](docs/MVP_RUNBOOK.md#legacy-timezone-migration).

**Terminal 2 — Next.js client UI:**

```bash
env NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000 npm --prefix client-app run dev -- --hostname 127.0.0.1
```

Open [http://127.0.0.1:3000/jobs](http://127.0.0.1:3000/jobs) (`/` redirects to `/jobs/`) and [API docs](http://127.0.0.1:8000/docs).

## Install (offline / packaged)

To hand the tester to a machine without internet access, build a bundle with `.venv/bin/python scripts/build_bundle.py`: one archive with every package, checksums, SBOMs and install steps (see [Offline bundle](docs/MVP_RUNBOOK.md#offline-bundle)). The rest of this section does the same by hand.

One wheel bundles the static UI and the built-in datasets and serves it from a single FastAPI process, with no CDN assets and no outbound calls except the model endpoints you configure. Build once where Node is available (the wheel build fails if `client-app/out` is missing):

```bash
NEXT_PUBLIC_API_BASE_URL="" npm --prefix client-app run build
.venv/bin/python -m pip wheel . --no-deps -w dist
```

On the target machine (Python 3.12+), install the wheel and its dependencies from a wheelhouse and start it on loopback:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --no-index --find-links wheelhouse --require-hashes -r requirements.lock
.venv/bin/python -m pip install --no-index --no-deps dist/llm_reliability_analytics-*.whl
env LLM_RELIABILITY_DB_PATH="$PWD/reliability.duckdb" .venv/bin/llmrel serve
```

Open [http://127.0.0.1:8000/jobs/](http://127.0.0.1:8000/jobs/). Fill the wheelhouse on a connected machine with `pip download --require-hashes -r requirements.lock -d wheelhouse`. `HTTPS_PROXY`, `NO_PROXY` and `SSL_CERT_FILE` are honoured for outbound model calls.

## First Evaluation

1. Open **New Job** (`/jobs/new`). The featured bundled dataset `data/raw/curated_realistic_v1.jsonl` is pre-selected alongside `mock-baseline`.
2. Leave `repeat_count` at `3` (the default) to measure `pass^k` and `pass@k`. For real models, raise `temperature` (e.g. `0.2–0.7`) if you want to measure sampling variance — at `temperature = 0`, repeated attempts are nearly identical.
3. Click **Create and Run** to create the job, freeze its dataset snapshot, start execution immediately, and jump to the job page (`/jobs/detail/?id=<job_id>`) (or click **Create Draft Job** to review settings before running).
4. Inspect summary metrics, weakest categories, failed attempts, and per-attempt grader traces.
5. Click **Run the same evaluation with another model** on the job page to create a comparable run, then compare them at `/compare` with 95% confidence intervals and exact sign-test verdicts (`improved`, `regressed`, or `within_noise`).

To choose between several models, open **Advisor** (`/advisor`): it runs each candidate on the same frozen dataset and reports a clear winner, a top tier, or not enough evidence. See [Choosing between models](docs/MVP_RUNBOOK.md#choosing-between-models-studies).

## Providers and Bundled Datasets

| Provider / Model | Behavior |
| --- | --- |
| `mock-baseline` | Deterministic mock baseline that passes most curated cases while keeping realistic failures for triage. |
| `mock-noisy` | Seeded answer perturbations; useful for testing repeat variance (`pass^k` vs `pass@k`). |
| `mock-failing` | Simulated per-attempt generation errors for verifying failure traces and exports. |
| `ollama` / `local` | Native Ollama API at `127.0.0.1:11434`. Install models with `ollama pull <model>` and verify with `ollama list` (`GET /models` reports discovery status). |
| `openai_compatible` | `POST {base}/chat/completions` on vLLM, LM Studio, OpenAI, OpenRouter, or Ollama `/v1`. Model names are free text. |
| `http` (config target only) | Your own JSON API (a RAG service, an agent), described by a request template and response paths in `llmrel.yaml`. |
| `python` (config target only) | Your own Python function, named in `llmrel.yaml` and run inside the tester's process, for systems with no HTTP API. |

For `openai_compatible`, configure the server environment (never the browser):
- `LLM_RELIABILITY_OPENAI_BASE_URL` (default `http://127.0.0.1:11434/v1`)
- `LLM_RELIABILITY_OPENAI_API_KEY` (optional Bearer token; never sent to the browser or echoed in errors)

For several endpoints, start the API with `llmrel serve --config llmrel.yaml` (sets `LLM_RELIABILITY_CONFIG`): each `openai_compatible` target then carries its own `base_url` and `api_key_env` (an env var name), and jobs select a target by id (the New Job form then shows a target select in place of provider and model). See `docs/MVP_RUNBOOK.md`.

There is no automatic fallback to mock when a real provider fails: missing models, bad credentials, or unreachable endpoints fail the job while keeping any attempts already scored, and timeouts record as failed attempts.

Bundled datasets listed by the API catalog:
- `data/raw/curated_realistic_v1.jsonl` — featured curated dataset across factual QA, extraction, structured JSON, numeric reasoning, classification, instruction following, and safety refusal.
- `data/raw/sample_test_cases.jsonl` (and its regression alias) — compact smoke fixture.
- `data/adversarial/mvp_adversarial_v1.jsonl` — adversarial fixture.

Custom JSONL/CSV paths refer to files on the **backend filesystem**, not browser uploads.

## Dataset Format & Grader Reference

Evaluation datasets are `.jsonl` (one JSON object per line) or `.csv` files. Relative paths are resolved as-is first, then under `data/raw/`, `data/adversarial/`, and `data/`.

### Row Schema

| Field | Required | Type / Values | Notes |
| --- | --- | --- | --- |
| `prompt` | Yes | `string` | Input prompt sent to the model. |
| `expected_answer` | Yes | `string` | Reference answer, `\|\|`-separated alternatives, keyword list, regex, or JSON schema string. |
| `category` | Yes | `string` | Grouping label for per-category pass rates (e.g. `factual_qa`, `numeric_reasoning`). |
| `difficulty` | Yes | `easy` \| `medium` \| `hard` | Case difficulty level. |
| `oracle_type` | Yes | Grader name (table below) | Selects the deterministic grader for this case. |
| `id` | Optional | `string` | Stable case identifier; auto-generated UUID if omitted or blank. |
| `metadata` | Optional | JSON object (JSON string in CSV) | Grader-specific options (defaults to `{}`). |
| `dataset_version` | Optional | `string` | Defaults to `"v1"`. |
| `test_source` | Optional | `regression` \| `trace_replay` \| `adversarial` \| `synthetic` | Defaults to `"regression"`. |
| `status` | Optional | `draft` \| `approved` \| `archived` | Only `approved` rows and rows without a status enter a job. |
| `provenance` | Optional | `{"kind": "trace", "ref": "<traceId>/<spanId>", "model": "..."}` | Written by `llmrel import-traces` (see the [runbook](docs/MVP_RUNBOOK.md#test-cases-from-production-traces)). |

Example JSONL row:

```json
{"id": "math_01", "category": "numeric_reasoning", "difficulty": "easy", "prompt": "Compute 24 - 13. Output ONLY the number.", "expected_answer": "11", "oracle_type": "numeric_tolerance", "metadata": {"tolerance": 0.0, "strict_output": true}}
```

### Graders (`oracle_type`)

| `oracle_type` | How it grades | Common `metadata` options |
| --- | --- | --- |
| `exact_match` | Normalizes whitespace/casing/punctuation and checks exact match, phrase containment, or bare numeric equivalence. | `strict_output`, `strict_exact`, `allow_substring_match`, `valid_answers`, `number_tolerance`, `partial_threshold`, `partial_as_correct` |
| `keyword_match` | Checks whether normalized keywords appear in the normalized output (reads `metadata.keywords`, or comma/`\|\|`-separated `expected_answer`). | `keywords` (list), `mode` (`"all"` default or `"any"`), `threshold` |
| `numeric_tolerance` | Parses a numeric value from output and passes when `\|actual - expected\| <= tolerance`. | `tolerance` (default `0.0`), `strict_output`, `valid_answers` |
| `json_schema` | Parses output with `json.loads` and validates against a JSON Schema from `metadata.schema` (or JSON in `expected_answer`). | `schema` (JSON Schema object or JSON string) |
| `regex_match` | Runs `re.search` against patterns from `metadata.valid_patterns` or `\|\|`-separated `expected_answer`. | `valid_patterns` (list), `mode` (`"any"` default or `"all"`), `ignore_case` (default `true`), `strict_patterns` (default `true`) |
| `word_overlap` | Jaccard token-overlap score against expected answer(s). Replaces `semantic_similarity` (`semantic_similarity` and `semantic_match` remain accepted as backward-compatible aliases). | `similarity_threshold` (default `0.6` in job runs / `0.7` direct), `valid_answers` |
| `composite_rule` (alias: `custom`) | Combines required keywords, forbidden keywords, and regex constraints; all active rules must pass. | `must_contain` (list), `forbidden_keywords` (list), `regex_constraints` (list), `ignore_case` |

### Common `metadata` & Grading Options

- **`\|\|` alternatives in `expected_answer`**: Split into multiple acceptable answers for `exact_match`, `numeric_tolerance`, `word_overlap`, `regex_match`, and `composite_rule` (or pass `metadata.valid_answers` as a list).
- **`strict_output: true`**: Demands only the answer. In `numeric_tolerance`, anything other than a bare number fails as `format_violation`; in `exact_match`, an answer embedded in a longer sentence fails as `format_violation` (unless `allow_substring_match` is explicitly set).
- **`allow_substring_match`**: Boolean on `exact_match` (defaults to `not strict_exact`); when explicitly set, overrides `strict_output` containment rejection.
- **`tolerance`**: Absolute numeric tolerance on `numeric_tolerance` (e.g. `0.01`).
- **`keywords`**: Explicit list of required keywords for `keyword_match`.
- **`schema`**: JSON Schema object (or JSON string) for `json_schema`.
- **`valid_patterns`**: Explicit list of regex strings for `regex_match`.

## Interpreting Metrics & Comparisons

Headline metrics are disaggregated with no composite score:
- **Pass rate** — accuracy over all attempts, shown with a 95% confidence interval in `/compare`: a per-case t-interval when every case has 2+ repeats (Wilson over cases if that collapses), Wilson over attempts for single-attempt runs.
- **pass^k** — share of unique cases where *every* one of `k` attempts passed (consistency).
- **pass@k** — share of unique cases with *at least one* passing attempt (capability ceiling).
- **Schema pass rate** — pass rate on `json_schema` attempts only.
- **Latency p50 and p95** — paired with `latency_sources` (mock latency is simulated, not a real benchmark).

`pass^k` and `pass@k` require `k >= 2` attempts per case (otherwise `N/A`).

Run comparison (`/compare`) computes per-case flips and an exact two-sided sign test on cases whose pass count changed (`improved`, `regressed`, or `within_noise` at `alpha = 0.05`). It also reports the paired difference (mean per-case pass-fraction change with a 95% t-interval) and the minimum detectable difference (MDE, 80% power); the verdict is `inconclusive` instead of `within_noise` when the sign test is not significant and either the MDE exceeds the effect you care about (`min_effect`, default 10 points) or fewer than 6 cases changed, and `cases_needed` estimates how many cases would detect that effect. The backend refuses non-comparable runs (HTTP 409) when frozen dataset hash/version, evaluation mode, per-case grader configuration, temperature, max tokens, repeat count, timeout, seed, top_p, or case coverage differ. Provider may differ only when both runs are real executions (`ollama` vs `openai_compatible`); comparing mock against real is refused.

## Operational Details, Queue CLI & Report Semantics

- **Single writer & async execution:** Do not run multiple uvicorn workers or `--reload` during evaluations. The API acquires a per-database lock before schema init and restart recovery. `POST /evaluation-jobs/{job_id}/run` returns HTTP 202 and schedules execution on an in-process single worker thread; the client polls for progress. Appending `?wait=true` blocks until completion (used by tests and the queue CLI).
- **Frozen snapshots:** Job creation validates and freezes the normalized case snapshot (after limit/version resolution) and records `dataset_sha256`. Later edits to source files do not affect existing jobs, retries, or duplicates.
- **Crash & cancel safety:** Each scored attempt and trace is persisted incrementally to DuckDB. A graceful API shutdown stops the in-flight run after its current attempt (`canceled` with partial evidence) and leaves waiting jobs queued; after a hard kill, startup marks interrupted runs `failed`.
- **Oracle provenance:** Runs without recorded per-case grader configuration are `research_only` and excluded from comparisons. Read `measurement_notes`, `schema_case_count`, `schema_attempt_count`, and `latency_sources` alongside headline metrics.
- **Exports:** CSV exports all stored failed attempts with quoted fields and spreadsheet-formula neutralization (no 5,000-row cap). JSON includes `failed_case_total` and a labeled `failed_cases_sample`. Exports during an active run contain only evidence persisted so far.
- **Queue CLI & offline maintenance tools:** For scripted batch draining over HTTP, the queue CLI calls `POST /evaluation-jobs/process-queue?wait=true` in enqueue order, skipping claim conflicts without failing later jobs:

```bash
env PYTHONPATH=src LLM_RELIABILITY_API_BASE_URL=http://127.0.0.1:8000 .venv/bin/python -m llm_reliability_analytics.cli.process_queue --max-jobs 5 --poll-interval-seconds 3 --iterations 20
```

Candidate generation (`llm_reliability_analytics.cli.generate_candidates`) and direct batch runs (`llm_reliability_analytics.cli.run_batch`) are offline maintenance tools only — stop the API server before running them against the same DuckDB file.

See the [MVP Runbook](docs/MVP_RUNBOOK.md) for environment variables, CORS, backup/restore, failure recovery, and isolated verification.

## Repository Map

| Path | Responsibility |
| --- | --- |
| `client-app/` | Next.js evaluation workflow, comparison UI, and HTTP adapters |
| `src/llm_reliability_analytics/api/` | Product and internal FastAPI routes |
| `src/llm_reliability_analytics/workflow/` | Job state machine and evaluation orchestration |
| `src/llm_reliability_analytics/storage/` | DuckDB persistence and migrations |
| `src/llm_reliability_analytics/runner/`, `oracles/` | Provider calls and deterministic graders |
| `src/llm_reliability_analytics/analytics/`, `reporting/` | Metrics, statistical comparisons, and exports |
| `tests/` | Python regression suite (install `requirements.lock`; uses isolated DBs) |
| `data/` | Bundled datasets, fixtures, and local operational data |

See [Architecture](docs/ARCHITECTURE.md) for system boundaries and the [product spec](docs/PRODUCT_DIRECTION_SPEC.md) for the plan.
