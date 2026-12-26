# MVP Runbook

This is the supported trusted-local operating procedure. Product decisions and acceptance
criteria are in the [product spec](PRODUCT_DIRECTION_SPEC.md).

## Supported topology

Run one FastAPI process with one worker per database. The Next.js client and the
queue CLI call that process over HTTP. Bind both servers to `127.0.0.1`.
There is no authentication; CORS does not provide access control. The API answers only to
loopback host names (see `LLM_RELIABILITY_ALLOWED_HOSTS` below) and refuses changes that come from
another website.

The POSIX advisory ownership lock is acquired before schema initialization and
startup recovery. A second cooperating API fails with `another API owns this
database`. The `.duckdb.api.lock` file may remain after shutdown; its existence
alone does not mean an owner is running. Do not delete it while processes are
active. The lock does not protect against standalone scripts opening DuckDB.

Do not use multiple API workers or reload while evaluations are active. Stop the
API and queue polling before direct database maintenance or manipulation of
backend-managed dataset files.

## Setup and startup

Run these commands from the repository root. They use explicit executables and
`env`, so no shell activation is required in bash or fish. CI tests Python 3.12
and 3.14 with the locked packages, and builds the client with Node 22.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
npm --prefix client-app ci
```

`requirements.lock` pins the packages the tool needs, with hashes; CI and the test
commands use `requirements-dev.lock`, the same versions plus the test tools.
`pyproject.toml` keeps the version ranges as the input for deliberate upgrades
(`uv pip compile`, command in each header; `requirements.lock` first).

Start each server in a separate terminal at the repository root. The supported
stack consists of **two processes**:

```bash
env LLM_RELIABILITY_DB_PATH="$PWD/data/reliability.duckdb" .venv/bin/python -m uvicorn llm_reliability_analytics.main:app --app-dir src --host 127.0.0.1 --port 8000 --workers 1
```

```bash
env NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000 npm --prefix client-app run dev -- --hostname 127.0.0.1
```

Open the [client](http://127.0.0.1:3000/jobs) (or `/`, which opens `/connect/` until a target or a demo run exists, then `/jobs/`) and
[OpenAPI description](http://127.0.0.1:8000/openapi.json).
The client menu links Jobs, Test Sets, Compare, Advisor, Connect and New Job.
`GET /health` confirms HTTP availability.

## Offline bundle

Build on a connected machine with Node, `uv` and the project `.venv`:

```bash
.venv/bin/python scripts/build_bundle.py [--target linux-x86_64|linux-aarch64|macos-arm64] [--out dist]
```

`dist/llmrel-<version>-<target>.tar.gz` holds the wheel, the runtime packages at the versions in
`requirements.lock`, `requirements.txt` with hashes, `SHA256SUMS`, CycloneDX SBOMs
for the Python packages and the UI, an example config, this runbook and `INSTALL.txt`. The script
prints the archive's own SHA-256; send it to the client separately.

- The target needs Python 3.12 and glibc 2.28 or newer (RHEL 8, Debian 10, Ubuntu 20.04), or
  macOS 14 or newer on Apple silicon. Alpine is not covered. Windows does not work: the API
  server uses a POSIX file lock; use WSL.
- Only the linux-x86_64 bundle has been installed and run (in `python:3.12-slim` with networking
  disabled). For the other two only the availability of every package was checked.

## Environment and CORS

| Variable | Consumer | Default / meaning |
| --- | --- | --- |
| `LLM_RELIABILITY_DB_PATH` | API and offline Python tools | Repository `data/reliability.duckdb`; set an absolute path explicitly. |
| `LLM_RELIABILITY_LEGACY_TIMEZONE` | Schema migration | No default for populated legacy timestamps; original writer's IANA timezone is required. |
| `LLM_RELIABILITY_CORS_ORIGINS` | API | Comma-separated origins of other pages that may call the API; defaults to `http://localhost:3000,http://127.0.0.1:3000`. |
| `LLM_RELIABILITY_ALLOWED_HOSTS` | API | Comma-separated host names, without ports, that the API answers to besides `127.0.0.1`, `localhost` and `::1`. Needed for a reverse proxy, and for a system in a container that calls the recorder or sends telemetry under another name, such as `host.docker.internal`. `llmrel serve --host` adds its own address. Any other name gets a 403. |
| `LLM_RELIABILITY_OPENAI_BASE_URL` | API | Base URL for `openai_compatible` provider; defaults to `http://127.0.0.1:11434/v1` (local Ollama). |
| `LLM_RELIABILITY_OPENAI_API_KEY` | API | Optional Bearer token for `openai_compatible` provider; default empty. Read only by the backend server, never from requests or the browser; not echoed in errors. Paid endpoints are opt-in. |
| `LLM_RELIABILITY_CONFIG` | API | Path to an `llmrel.yaml` (see CI gate below), set by `llmrel serve --config FILE` after validating it. With it, jobs must name a `target_id`; targets supply provider, model, endpoint and key. Unset: the built-in providers above, unchanged. |
| `NEXT_PUBLIC_API_BASE_URL` | Next.js browser client | `http://localhost:8000`; configure before starting development or building production assets. |
| `LLM_RELIABILITY_API_BASE_URL` | Queue CLI only | `http://127.0.0.1:8000`. |
| `LLM_RELIABILITY_API_ACTION_TIMEOUT_SECONDS` | Queue CLI only | `3600`; transport timeout for synchronous queue processing (`?wait=true`). |

An origin includes scheme, host and port. If the client runs on a different port,
set its exact origin in `LLM_RELIABILITY_CORS_ORIGINS` before starting FastAPI.
`localhost` and `127.0.0.1` are different browser origins. Backend Python processes
read their process environment; these commands do not assume `.env` loading.

## Jobs and queue processing

Create a draft using a backend-listed dataset and model (`mock-baseline`, local Ollama,
or an OpenAI-compatible endpoint), then explicitly run or queue it. The three demo presets
use two tracked files: `data/raw/sample_test_cases.jsonl` and
`data/adversarial/mvp_adversarial_v1.jsonl`. Regression v1 is a labeled alias of the
sample data. A dataset path names a file on the server, or `set:<name>@<version>`, one version of a
[test set](#test-sets).

Supported providers:
- `mock-baseline`: Deterministic rule/hash-based answers; not guaranteed correct.
- `mock-noisy`: Seeded answer perturbations; some normalize to the same scored answer.
- `mock-failing`: Simulated per-attempt generation errors, useful for evidence/export checks.
- `ollama` / `local`: Native Ollama API at `127.0.0.1:11434`; the chosen model must be installed and reachable.
- `openai_compatible`: POST `{base}/chat/completions` on any OpenAI-compatible server (vLLM, LM Studio, OpenAI, OpenRouter, Ollama `/v1`). Base URL from `LLM_RELIABILITY_OPENAI_BASE_URL` (default `http://127.0.0.1:11434/v1`), optional key from `LLM_RELIABILITY_OPENAI_API_KEY` sent as a Bearer token. Both read only from the API server environment, never from requests or the browser; the key is not echoed in errors. Paid endpoints are opt-in. Model names are free text in the create form. With a config loaded, a target's own `base_url` and `api_key_env` replace these two variables (below). Live check on 2026-11-21: `qwen2.5:0.5b` on local Ollama completed 10/10 attempts both natively and via `openai_compatible` through the async path.

Job creation saves the effective normalized case snapshot and SHA-256. The hash
describes the snapshot after limit and version resolution, not source-file bytes.
Retry and duplicate preserve an existing snapshot and hash in the new linked draft.
Older jobs without a snapshot validate current source inputs before creating a new
snapshot, so they cannot promise frozen retry until that succeeds.

Execution is asynchronous: `POST /evaluation-jobs/{job_id}/run` returns HTTP 202 immediately;
a draft becomes queued and one in-process worker thread runs jobs one at a time for DuckDB's
single writer. The client polls queued and running jobs. Appending `?wait=true` waits for the
result (used by tests and the queue CLI); the run still takes its turn on the same thread. `POST /evaluation-jobs/process-queue`
returns 202 and schedules up to `max_jobs` oldest queued jobs; `?wait=true` waits for
them. Requests return 202 immediately, so HTTP timeouts do not affect runs.

Run this HTTP-only queue client alongside the API:

```bash
env PYTHONPATH=src LLM_RELIABILITY_API_BASE_URL=http://127.0.0.1:8000 .venv/bin/python -m llm_reliability_analytics.cli.process_queue --max-jobs 5 --poll-interval-seconds 3 --iterations 20
```

The queue CLI command is unchanged and passes `wait=true` itself. For one processing pass,
omit the polling options. `--max-jobs` is bounded at 500; `--api-base-url` and
`--request-timeout-seconds` override the corresponding defaults. This processes the global
queue in enqueue order. Per-job failures are recorded without abandoning later eligible jobs.
Each pass processes its initial queue snapshot; claim conflicts from another processor are
skipped without failure or counting and remain eligible for a later poll. Inspect the queue
and individual job state for failure details. The CLI summary is not a per-job success report.

Draft and queued jobs can be canceled outright. A running job shows live progress
(attempts done of total) and a **Stop Run** action: the run stops after its current
attempt, keeps and scores the attempts already made, and ends `canceled` with the reason.
Partial runs are not comparable and report pass^k/pass@k as N/A. A job marked running by
another process cannot be stopped here (409). Completion describes finished execution, so
a completed job may contain incorrect answers or simulated per-attempt generation failures.

## Shutdown and interruption recovery

1. Stop queue polling and avoid new UI mutations.
2. Stop FastAPI gracefully (Ctrl+C once) and wait for it to exit. A running evaluation
   stops after its current attempt and is saved as `canceled` with its partial
   evidence; jobs waiting in the worker stay `queued` for the next start. Stop the
   Next.js client before maintenance so no one mistakes it for an available service.
3. If the backend was killed during execution, restart one API with the same DB path.
   Startup recovery marks persisted running jobs and runs failed, preserving linked
   artifacts and any evidence already written. Waiting jobs remain queued.
4. Review the failed job and partial evidence, then create a new retry. Do not edit
   status columns manually to claim success or rerun the original job in place.

If startup reports an ownership conflict, find and stop the existing owner before
continuing. If it requests a legacy timezone, follow the next procedure. An HTTP
outage does not itself prove a job failed; inspect state after reconnection.

## Backup and restore

Perform backups with the API and every direct DB process stopped. Use unique paths
and preserve the original until restoration is checked. The examples below contain
placeholder paths; replace them deliberately before running.

1. After a clean shutdown, checkpoint the selected DB offline so the database file
   contains its committed state. If a previous crash left a WAL, preserve the DB and
   WAL together before attempting recovery; do not delete the WAL.

   ```bash
   .venv/bin/python -c 'import duckdb; c=duckdb.connect("/absolute/path/evaluation.duckdb"); c.execute("CHECKPOINT"); c.close()'
   ```

2. Copy the stopped DB to a unique backup path. Back up custom datasets separately if you need
   them; a DuckDB backup does not include files under `data/`.

   ```bash
   cp -p /absolute/path/evaluation.duckdb /absolute/path/backups/evaluation-YYYYMMDD-HHMMSS.duckdb
   ```

3. Restore to a new file, then start the API against that file. This preserves the
   existing database while checking restored job counts, linked runs and reports.

   ```bash
   cp -p /absolute/path/backups/evaluation-YYYYMMDD-HHMMSS.duckdb /absolute/path/restored.duckdb
   env LLM_RELIABILITY_DB_PATH=/absolute/path/restored.duckdb .venv/bin/python -m uvicorn llm_reliability_analytics.main:app --app-dir src --host 127.0.0.1 --port 8000 --workers 1
   ```

The ownership lock file is not evaluation data and does not need to be restored.
Keep backups outside paths that routine cleanup or dataset export may overwrite.

## Legacy timezone migration

Naive legacy `TIMESTAMP` values do not identify their original timezone. Populated
legacy tables therefore fail startup without an explicit original-writer zone.
Do not infer that zone from the current machine's location. If it is unknown, retain
the original and resolve its provenance before conversion.

1. Stop every process accessing the DB. Make a stopped-file backup using the
   preceding procedure, then make a separate working copy for migration.
2. Initialize that copy with the known original timezone. The example zone below
   is illustrative, not a recommendation for existing records.

   ```bash
   env PYTHONPATH=src LLM_RELIABILITY_DB_PATH=/absolute/path/migration-copy.duckdb LLM_RELIABILITY_LEGACY_TIMEZONE=America/New_York .venv/bin/python -c 'from llm_reliability_analytics.storage.db import initialize_schema; initialize_schema()'
   ```

3. Check representative timestamps and record counts against known events. The
   migration changes naive timestamps into timezone-aware values, with database
   connections using UTC. It creates an additional timestamped `.bak` beside a
   populated legacy DB before conversion; retain the independent backup as well.
4. Start one API against the verified copy without the migration variable. Startup
   may also reconcile interrupted execution state. Switch the configured DB path
   only after checking expected jobs and evidence through the API.

The migration discovers naive timestamp columns across `main` tables. Confirm the
selected zone is appropriate for the legacy data as a whole; mixed historical
writer timezones require separate recovery work. A timezone setting cannot recover
information that was never recorded.

## Reports and evidence

Inspect expected and actual answers, oracle configuration, attempt identity, score,
explanation, and latency source. Use oracle profile `default`, which applies the
dataset's per-case oracle rather than a separate user-configured scoring policy.

- Markdown adds job configuration and dataset context to the run report.
- JSON identifies `failed_case_total` separately from `failed_cases_sample`.
- `GET /evaluation-jobs/{job_id}/failed-cases.csv` exports all stored failed
  attempts, with quoted fields and spreadsheet-formula neutralization. It is not
  capped at the JSON sample size or 5,000 rows.
- During execution, exports can contain only the evidence persisted so far.
- `POST /evaluation-jobs/{job_id}/regrade` grades the saved answers of a completed job again
  without calling the model. Send `edits` (`test_case_id`, `oracle_type`, `expected_answer`,
  `metadata`), or `rules_from_job_id` to use the rules of another job with the same questions.
  It is a preview unless `save` is true; saving makes a new completed job that records
  `regraded_from`. A saved rule must be valid, and the source job never changes.

Headline metrics are disaggregated:
- **Pass rate** (accuracy over all attempts)
- **pass^k** (share of unique cases where all k attempts pass)
- **pass@k** (share of unique cases with at least one passing attempt)
- **Schema-only pass rate** (pass rate on `json_schema` attempts only)
- **Latency p50 and p95**
- **Unstable cases**: cases that passed some repeats and failed others, each with its flip rate
  (the chance that two of its attempts disagree). Needs 2 or more repeats.

`pass^k` and `pass@k` are N/A unless every case has the same k ≥ 2 attempts. There is
no composite score.

Comparison lives in the Next.js client at `/compare` (also linked from completed jobs):
select baseline and candidate completed jobs to view metric deltas, pass rate by
category, and per-case regressions/improvements. Internal metrics run behind FastAPI,
reusing persisted results through `fetch_results_for_run` and shared analytics.
The backend refuses non-comparable runs with HTTP 409 (mismatches in dataset hash/version,
evaluation mode, per-case oracle configuration, temperature, max tokens, repeat count,
timeout, seed, top_p, or case coverage), and the page explains the reasons. Provider and mode
may differ only when both runs are real executions (`ollama` vs `openai_compatible`);
comparing mock against real is refused. Unknown configuration evidence is marked
`research_only` and excluded from comparisons. Read the measurement notes alongside the
headline values; mock latency is simulated, not a real provider benchmark.

Error types worth knowing:

- `format_violation`: the expected answer is there, but inside other text. Ask for the answer alone
  in the prompt, or set `allow_substring_match` on the case.
- `cut_off`: the answer stopped at the output token limit. Raise the limit, and the timeout with it:
  models that reason before they answer need thousands of tokens.
- `LLMServiceUnavailableError`, `LLMRequestError` and similar: the call failed and nothing was graded.

## Test sets

Test sets live in the database (table `test_sets`) and are edited under **Test Sets**. A save adds a
version; saved versions never change.

- `GET /test-sets` lists the newest version of every set. `GET /test-sets/{name}?version=N` returns one
  version with its cases and the list of versions; without `version` it returns the newest.
- `POST /test-sets` saves. `based_on` is the newest version you have seen, 0 for a new set; a 409 means
  that someone saved a newer one. Give exactly one source: `cases`, `content` with `format` (`jsonl` or
  `csv`, at most 20 million characters), `input_path` (a file on the server or another set), or `job_id`.
- `job_id` with the set the job used takes over only the grading rules; everything else in the set stays.
  The save is refused if the question of one of these cases has changed since the job ran. With a new
  name it saves the cases of the job.
- Refused: an invalid row, a repeated id, a case without a question or a category, a rule that cannot be used, a file
  that is not UTF-8, and a save without a change. The rules of drafts are not checked.
- Names have up to 80 characters of any language and start with a letter or a digit; `/`, `\` and `@` are
  not allowed. A set cannot be renamed or deleted yet.
- `llmrel run` reads files. For CI, download the set as `.jsonl` and commit it.

## Test cases from production traces

`llmrel import-traces` turns the LLM spans of an OpenTelemetry export into draft cases, offline:

```bash
llmrel import-traces traces.jsonl --out data/raw/from_traces.jsonl [--dataset-version traces-0.01]
```

- Input is OTLP-JSON: one document, or the JSONL of the Collector's `file` exporter. SDKs send
  protobuf by default, so put a Collector in front, or set
  `OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json` where the SDK supports it.
- Both attribute vocabularies are read: `gen_ai.*` (current and older names) and OpenInference.
- Instrumentation leaves prompts and answers out by default. Spans without them are listed with
  the variable to set: `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=span_only` for the
  Python instrumentors, `OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT=SPAN_ONLY` in the
  specification. Captured text can hold personal data; treat the export and the dataset alike.
- The answer in a trace is what the model said, not what is right. Every case is written with
  `status: draft`, and jobs ignore drafts. Review each row: correct `expected_answer` (`||`
  separates alternatives), choose `oracle_type` (`exact_match` is only a placeholder), set
  `category`, then set `status` to `approved`. Upload the file as a [test set](#test-sets) to do this in
  the app.
- Repeated prompt and answer pairs are imported once. A system prompt or a multi-turn
  conversation becomes one text with `System:` / `User:` labels.
- Exit codes: 0 drafts written, 4 unreadable input or an `--out` file that already exists (it is
  never overwritten), 5 no usable LLM span.

## Choosing between models (studies)

A study runs every candidate on one frozen dataset and says whether the best one is really
better. In the UI open **Advisor**, pick 2 to 10 candidates, press **Prepare Study**, check the
number of calls, then start it. Over HTTP: `POST /studies` (drafts only),
`POST /studies/{id}/start`, `GET /studies/{id}`. Two candidates can be one system with different
`settings`; they then need different version labels. From the command line, with the API stopped or
another `--db`:

```bash
llmrel run --config llmrel.yaml --out study.json   # two or more targets, no --target
```

| Verdict | Meaning |
| --- | --- |
| `clear_winner` | The leader is significantly better than every other candidate, on 30 or more cases |
| `top_tier` | The listed candidates cannot be told apart by a difference that matters (10 points) |
| `insufficient_evidence` | At least one candidate is `unresolved` (add cases or repeats) or `failed_calls` (its failed calls decide the result; fix them and run it again) |

Fewer than 30 cases is marked `preview`. P-values are exact sign tests against the leader,
Holm-adjusted for the number of candidates. The command exits 3 when a candidate failed or the
runs are not comparable, and 0 otherwise: a study recommends, it does not gate. A failed
candidate is left out of the ranking; retry its job to put it back into the study.

## CI gate

`llmrel run` with one target (or `--target`) runs one configured evaluation and exits non-zero when the gate fails:

```bash
llmrel run --config llmrel.yaml --out run.json [--target ID] [--dataset ID] \
  --baseline baseline/run.json --junit llmrel-junit.xml --summary-md llmrel-summary.md \
  --min-pass-rate 0.8 [--min-effect 0.10] [--fail-on-inconclusive] [--db PATH]
```

Minimal `llmrel.yaml` (relative dataset paths resolve against the config file; a file only for the app
needs no `datasets`):

```yaml
version: 1
targets:
  - {id: mock, provider: mock, model: mock-baseline}
datasets:
  - {id: curated, path: data/raw/curated_realistic_v2.jsonl}
```

Targets and defaults:

- An `openai_compatible` target may set `base_url`: a literal `http(s)` URL with no embedded
  credentials, query, fragment or whitespace. Omitted, the target uses
  `LLM_RELIABILITY_OPENAI_BASE_URL`, then local Ollama.
  The client adds `/chat/completions`. `extra_body` holds further request fields the server needs, for
  example `{chat_template_kwargs: {enable_thinking: false}}`; it cannot replace a field the tester sends itself.
- `api_key_env` is the NAME of the environment variable that holds the key, in upper snake case
  such as `VLLM_KEY`; never the key itself. A target with a `base_url` and no `api_key_env` sends
  no key. The global `LLM_RELIABILITY_OPENAI_API_KEY` is sent only to a target without a `base_url`.
- Job creation, `llmrel run` (exit 4) and the run itself fail when the named variable is unset or
  empty (`targets.ID.api_key_env: environment variable NAME is not set`) or holds anything but
  printable ASCII (`... must hold a printable ASCII key`). The key value is never printed.
- `defaults.seed` (default 42) is the base seed: attempt n sends `seed + n - 1`. `defaults.top_p`
  is sent only when set. Both are stored with the run and checked by the comparison rules; two
  runs that both leave `top_p` unset stay comparable. A seed does not guarantee determinism on
  batching servers (vLLM, llama.cpp), so measure the noise floor with `repeat_count`.

A connection saved on the Connect page is the same target without a file: its key lies in the database,
and `api_key_env` or `token_env` in it is only a name for the exported text. `llmrel run` reads files only.

The API server reads the same file: start it with `llmrel serve --config llmrel.yaml`, or set
`LLM_RELIABILITY_CONFIG`. With a config loaded:

- Every job names a target: `target_id` on job creation, and optionally on
  `/evaluation-jobs/{id}/duplicate` to move the copy onto another target. The target decides
  provider, model and endpoint. The bundled UI then shows one target select on New Job (with the
  config defaults prefilled) and "Run it again with a change" on the job page.
- The config `defaults` (temperature, max tokens, repeat count, timeout, seed, `top_p`) fill
  every field the request leaves out.
- `GET /evaluation-jobs/options` lists `targets` (id, provider, model, model version and settings with
  their defaults) and `defaults`. A job request can never set a URL or a key, and keys are never returned. A failure
  reason may name the endpoint URL and the key variable.
- The file is re-read on every job create, duplicate, run and options call, so edits apply
  without a restart. An invalid file makes the options call return 503 with the `file:line`
  reason, and job calls fail with the same reason.
- A job runs, and is retried or duplicated as it is, only while its target still has the same
  provider and model. After the target changes or is removed, the job fails with the reason, and
  a copy needs an explicit `target_id`, which takes the target's current model and version label.
- A job without a target (made before the config) cannot be run or retried; duplicate it with a
  `target_id` to move it onto a target. A job that names a target which is in neither the config nor the saved connections cannot be run
  or retried either; duplicate it with a provider and model.

### Settings of a target

`settings` on a target names what a job may change, with the default values: true or false, a
number, or text of up to 100,000 characters. A job sends `settings` with only the values it
changes; an unknown name or another kind of value is refused. The job stores the full set it used.
Retries and plain copies keep it; a copy with a `target_id` starts from the defaults of that target,
so send the `settings` you want to keep.

- `ollama`, `local` and `openai_compatible` always accept `system_prompt` (empty by default: no system
  message is sent, but a prompt built into the model may still apply). They accept nothing else.
- An `http` target puts settings into its body: every slot that is not
  [built in](#http-targets-your-own-api) is a setting and needs a default, and every setting needs a slot. A lone slot keeps the type of the value.
- A `python` target receives them in `options["settings"]`. `mock` accepts none.
- Different settings never block a comparison. `/compare`, `run.json` (`differences`) and the CI summary
  list what changed. `target_sha256` does not include them.
- Settings are stored and shown in full. Never put a key or a password there.

### Test connection and server fingerprint

"Test connection" beside the target select on New Job (`POST /targets/{id}/check`) sends one
prompt with the config defaults and the settings entered on the form, and shows the raw response beside
the extracted fields. In the request they are `settings`; without it the defaults of the target are
used. It is a real call to your system; nothing is stored.

Every run on a real provider also records what the server says about itself in
`test_runs.metadata.fingerprint` (job page, `GET /evaluation-jobs/{id}`, `run.json`): server kind
and version, and digest, quantization, model root or context length where the server exposes
them. Ollama, vLLM and llama.cpp are recognised; anything else is `weak: true`. `target_sha256`
is a hash of the target definition, so a changed URL, template or path under the same id shows.
Probes take at most 5 s each and never fail a run; failures are listed in `probe_errors`.
The fingerprint does not affect comparison eligibility, and it does not replace the version label.

### `http` targets (your own API)

A system behind your own HTTP API (a RAG service, an agent, a gateway) is a target with
`provider: http`, a `model` label that is never sent, and an `http:` block; see the commented
example in `docs/llmrel.example.yaml`.

- `url` is literal; `method` is POST (default), PUT or PATCH; `headers` are literal and must
  not carry credentials (names like `Authorization`, `Cookie`, `*token*`, `*api-key*` are refused).
- `body` is a JSON template with quoted slots. Built in are `"{{prompt}}"`, `"{{seed}}"`,
  `"{{session_id}}"` (a new UUID for every attempt), `"{{temperature}}"` and `"{{max_tokens}}"`; every
  other slot comes from the [settings](#settings-of-a-target) of the job, and a setting with the name of
  one of the last three replaces it. A lone slot keeps the type of its value. What has no slot is not
  sent: New Job and the job page name a temperature or length limit that never reaches the system.
- Send `{{session_id}}` to any system that remembers a conversation. Otherwise the test questions share
  one, and each answer depends on the questions before it. Some systems accept only ids they gave out
  themselves: Dify starts a new conversation when `conversation_id` is left out, a Letta agent forgets
  when `message_buffer_autoclear` is on. Otherwise use a `python` target that opens a conversation first.
- `response` paths use dotted keys, `[n]` indices and `[*]` for every item (`data.items[0].text`,
  `messages[*].text`, `$` for the whole body). Several texts are joined with line breaks; items
  without the key are skipped as long as one has it. `output` is required, `contexts` and `tool_calls`
  are optional arrays. A missing key or a null output is a per-attempt error that names what was
  expected and quotes the start of the body. A missing `contexts` or `tool_calls` path is no error,
  since many systems leave the field out when there is nothing to report; "Test connection" names it.
  It counts as unknown, so step rules fail as `steps_not_recorded`. If your system leaves the field out
  whenever it used nothing, set `missing_is_empty: true`: then it counts as an empty list.
- A streamed reply (`data:` lines, or one JSON per line) is read to its end as a list of events, so its
  paths start with `[*]`, and the pieces of the answer are joined as they came. For a Dify agent:
  `output: "[*].answer"`, `tool_calls: "[*].tool"`.
- `auth` names env vars, never values: `{type: bearer, token_env: X}`,
  `{type: api_key, header: X-API-Key, token_env: X}` or
  `{type: basic, username_env: U, password_env: P}`. The secret is read at job creation and at
  run start, and is replaced by `[redacted]` in every stored response.
- The job timeout is the request timeout. 429, 502, 503, 504 and dropped connections are re-sent
  at most twice (after 1 s, then 2 s), as for every provider; timeouts are never re-sent. A re-sent POST can repeat an
  action, so point agents with side effects at a test environment.
- 401, 403 and 404 stop the run after one request; list a status in `validate_status` (default:
  any 2xx) when your API answers it per prompt. Other statuses fail only that attempt.
- Proxy variables are honoured: for an internal host a proxy cannot reach, set `NO_PROXY`.
  `ca_bundle` (absolute path) replaces the default trust store for this target; `client_cert` and
  `client_key` (absolute paths, unencrypted key) enable mutual TLS. Python 3.13+ verifies strictly:
  a private CA needs `keyUsage: keyCertSign` and the server certificate an
  `authorityKeyIdentifier`.
- `tool_calls` entries can be a bare name, `{name, args}` (`arguments`, `input`, `parameters`
  and `toolInput` are also read) or the OpenAI `function` shape; `contexts` entries can be text or objects. Step rules
  (README, "Grade the steps") read both. An object names a source when one of its fields equals the
  name or is a path ending in it; a text entry only has to mention the name.
- Each attempt stores the response body (cut at 65,536 characters), contexts and tool calls in
  `test_results.target_result_json`. An opened attempt on the job page shows
  them. The traces API lists only failed attempts unless `only_failed=false`, and returns the reply only
  with `include_target_result=true`; `run.json` never contains it. The bodies hold whatever your
  API returned, including retrieved documents, so treat the database file accordingly.

### The recorder (tool calls without an adapter)

`recorder_upstream` on an `http` or `python` target is the base address of the model server the
system uses today. The system then uses `<tester address>/recorder/<target id>` instead; the rest
of the path is appended to `recorder_upstream`, so put `/v1` in one of the two, not both.

- `llmrel serve` and any other start of the API always serve the recorder. `llmrel run` opens it only
  for the run, on `--recorder-host` and `--recorder-port` (default `127.0.0.1:8000`).
- A system in a container or on another machine needs an address it can reach, and with
  `llmrel serve` that host name must be in `LLM_RELIABILITY_ALLOWED_HOSTS`. The tester has no access
  control, so open it only on a network you trust.
- Tool calls the target returns itself are used first. The model replies are read, not stored; each
  attempt keeps the tool calls and the number of model calls (`metadata.recorder`).
- If no chat call arrived, or a reply could not be read, the steps stay unknown and step rules fail
  as `steps_not_recorded`. "Test connection" shows `model_calls`, so check it first.
- After a timeout the next attempt waits until open model calls end. A timed-out agent that starts a
  new call later can still add it to the next attempt.
- Routing that the model does in plain text is not a tool call and is not seen.

### Live telemetry (tools and sources from OpenTelemetry)

`telemetry_wait` on an `http` or `python` target turns it on. The system sends its traces to
`<tester address>/telemetry/<target id>/v1/traces` over OTLP/HTTP, as protobuf (the exporters'
default) or JSON, with or without gzip. gRPC is not accepted: set the protocol to `http/protobuf`,
or put a Collector with an `otlphttp` exporter in front.

A system with no OpenTelemetry yet, here a LangChain or LangGraph service (tried with the SDK
1.46.2 and openinference-instrumentation-langchain 0.1.94):

```bash
pip install opentelemetry-distro opentelemetry-exporter-otlp-proto-http openinference-instrumentation-langchain
env OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=none OTEL_LOGS_EXPORTER=none \
  OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:8000/telemetry/support-agent/v1/traces \
  OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf OTEL_BSP_SCHEDULE_DELAY=500 \
  opentelemetry-instrument python -m uvicorn app:app
```

Without the two `none` settings the SDK also wants a metrics and a logs exporter and can fail to start.

| Read from a span | OpenInference | OpenTelemetry GenAI and OpenLLMetry |
| --- | --- | --- |
| A tool that ran | `openinference.span.kind = TOOL`, `tool.name`, `input.value` | `gen_ai.operation.name = execute_tool`, `gen_ai.tool.name`, `gen_ai.tool.call.arguments` |
| Retrieved documents | `openinference.span.kind = RETRIEVER`, `retrieval.documents.<i>.document.*` | `gen_ai.operation.name = vector_db_retrieve`, `documents` in `gen_ai.task.output` |

- Tools are ordered by their start time. Arguments that are not a JSON object become
  `{"input": "<text>"}`, so write the rule the way the job page shows the recorded call.
- Some systems export a tool span without its arguments. With the recorder also on, they are taken
  from the model's request for that tool; otherwise a rule can name the tool but not its arguments.
- Spans arrived but none is a tool span: no tool ran. A tool the framework does not instrument is
  therefore not seen, and `tools_forbidden` can pass wrongly for it.
- Spans arrived but none is a retriever span: the sources stay unknown, and source rules fail as
  `steps_not_recorded`. Try a question that needs each on the Connect page, which shows what arrived.
- No span arrived, or a batch could not be read: the steps stay unknown and step rules fail as
  `steps_not_recorded` (`metadata.telemetry.problem`).
- Steps the target returns itself are used first, then telemetry, then the recorder.
- The wait ends with the first batch sent after the answer. Exporters send in batches, every 5 s
  unless `OTEL_BSP_SCHEDULE_DELAY` is lower. A system that exports every span at once and has no
  web-server spans sends nothing after the answer, so each attempt waits the full time: lower
  `telemetry_wait` there. The wait is never part of the latency.
- A batch that arrives after the wait counts for the next attempt of that target, and so does traffic
  of other users of the same system. Use a test copy.
- `llmrel run` opens the receiver for the run on `--recorder-host` and `--recorder-port`.
- Trace content is read, not stored; each attempt keeps the tool calls, the documents and the span count.

### `python` targets (no HTTP API)

A system you can only call from Python is a target with `provider: python` and a function name.
`path` (default: the config file's directory) is added to the import path:

```yaml
- {id: support-agent, provider: python, model: support-agent, python: {callable: "my_adapter:answer"}}
```

```python
# my_adapter.py
def answer(prompt: str, options: dict):
    reply = my_agent.ask(prompt)          # options: model, temperature, max_tokens, top_p, seed, timeout, settings
    return {"output": reply.text, "contexts": reply.sources, "tool_calls": reply.calls}   # or just the text
```

- **This is your code running inside the tester**, with its permissions, environment variables and
  Python packages. Install the packages it needs into the tester's virtual environment. Only the
  config file can name a function; no request can. If you cannot accept that, put a small HTTP
  server in front of the system and use an `http` target.
- The module is imported when a job is created, so a wrong name is refused at once. It is imported
  once per process: restart `llmrel serve` after editing it. Module names must differ between
  targets.
- `output` is required (`0` and `""` are kept; a dict or list is stored as JSON); `contexts` and
  `tool_calls` are optional lists. Everything must be plain JSON values: convert your own objects
  first. An exception fails only that attempt, and its message is
  stored, so keep secrets out of it. Raise `ConnectionError` to stop the whole run when the
  system is down.
- After the job timeout the attempt fails, but Python cannot stop the call: it goes on in the
  background. Set your own timeouts from `options["timeout"]`. An `async` function needs a plain
  wrapper that calls `asyncio.run`.

Unknown keys, duplicate keys and bad values are rejected with `file:line: dotted.key: reason`.
`--target` and `--dataset` may be omitted only when the config lists one of each; otherwise
the CLI exits 4 and lists the ids. `llmrel schema` prints the JSON Schema; it is committed
as `docs/llmrel.schema.json` for editor validation, and `docs/llmrel.example.yaml` uses it.
The CLI opens its own database
(`--db`, default `llmrel.duckdb` next to the config file), so do not run it on a database the
API server is using; in CI use a fresh file per job. `run.json` of an accepted run is the
next baseline; it is compared with the same eligibility rules as `/compare`.

| Code | Meaning |
| --- | --- |
| 0 | Gate passed, or inconclusive (JUnit `<skipped>`) unless `--fail-on-inconclusive` |
| 1 | Significant regression versus the baseline (also when only failed calls cause it), or `--min-pass-rate` violated |
| 2 | Interrupted |
| 3 | Run failed (for example an unreachable endpoint); "could not measure" never exits 0 |
| 4 | Usage or config error, unreadable baseline, or baseline not eligible (reason on stderr) |
| 5 | Empty dataset or no results |

JUnit holds one test case per active gate and a `<failure>` only for a gate violation. The exit
code is the gate; the JUnit file is for display.

**Quarantine.** List the ids of unstable cases under the dataset. They still run and stay in
`run.json` and the report, but neither gate counts them, on the baseline side either:

```yaml
datasets:
  - {id: support, path: support.jsonl, quarantine: [case-017, case-042]}
```

Pick them from the report's "Unstable Cases" table. An id that is not in the run prints a warning,
and a run with every case quarantined exits 5. Studies ignore the list: an unstable case is
evidence about a candidate.

**Baseline.** Commit `baseline/run.json` so that a change to it is reviewed. Replace it with the
`run.json` of a good main-branch run after the dataset, the run settings or the grading rules of a
new llmrel version change; an old one is then refused as not eligible (exit 4).

GitHub Actions (baseline committed at `baseline/run.json`):

```yaml
- run: llmrel run --config llmrel.yaml --out run.json
        --baseline baseline/run.json --junit llmrel-junit.xml --min-pass-rate 0.8
- uses: actions/upload-artifact@v4
  if: always()
  with: {name: llmrel, path: "run.json\nllmrel-junit.xml"}
```

GitLab CI (restore the baseline from the previous pipeline's artifact or commit it):

```yaml
llmrel:
  script:
    - llmrel run --config llmrel.yaml --out run.json
      --baseline baseline/run.json --junit llmrel-junit.xml --min-pass-rate 0.8
  artifacts:
    when: always
    paths: [run.json]
    reports: {junit: llmrel-junit.xml}
```

Jenkins (declarative; `sh` fails the build on a non-zero exit, `junit` alone only marks it unstable):

```groovy
stage('LLM gate') {
  steps {
    sh 'llmrel run --config llmrel.yaml --out run.json --baseline baseline/run.json --junit llmrel-junit.xml --min-pass-rate 0.8'
  }
  post {
    always {
      junit 'llmrel-junit.xml'
      archiveArtifacts artifacts: 'run.json', allowEmptyArchive: true
    }
  }
}
```

Azure Pipelines:

```yaml
- script: >
    llmrel run --config llmrel.yaml --out run.json
    --baseline baseline/run.json --junit llmrel-junit.xml --min-pass-rate 0.8
- task: PublishTestResults@2
  condition: succeededOrFailed()
  inputs: {testResultsFormat: JUnit, testResultsFiles: llmrel-junit.xml}
```

The runner must reach the model endpoint, and the variables named by `api_key_env` or
`http.auth` must come from the CI system's secret store.

## Isolated verification

Verification is a separate step. Create a unique temporary directory and set
`LLM_RELIABILITY_DB_PATH` explicitly before invoking any test or API process. Never point
verification at the operational database.

```bash
env LLM_RELIABILITY_DB_PATH=/tmp/reliability-check/test.duckdb .venv/bin/python -m pytest -q
npm --prefix client-app audit --audit-level=moderate
npm --prefix client-app test
npm --prefix client-app run test:e2e
```

The browser suite builds a clean production copy of the client and serves it from two FastAPI
processes on ports 18000 and 18001 (without and with a config) and fresh temporary databases, so
it never reads `client-app/.env.local` or the operational DB.

Run the Python regression suite, client tests/build and API-backed browser checks.
Exercise bash and fish startup, client UI and queue CLI
execution, backup/restore and migration only on temporary copies.
Record commands, versions, results and remaining limits.
Live Ollama is optional and separate from deterministic mock checks; do not pull
models or invoke paid providers as part of the default release gate.
