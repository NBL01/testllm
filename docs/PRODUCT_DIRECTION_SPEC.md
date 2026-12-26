# Product Direction Spec: Standalone LLM Tester

Status: **proposed**, 2026-12-11. Evidence base:
[LLM tester integration reference](integration-research/reports/LLM%20tester%20integration%20reference.md)
(the "report"). Work already shipped is marked **done** with its commit.

## 1. Purpose and decisions

The product is a **standalone tester that a client runs inside their own network** to
test, and curate tests for, their own LLM systems: local models for specific tasks, RAG
pipelines, agents and internal HTTP APIs, often in proprietary or air-gapped
environments. We do not provide or host models. Local Ollama is a development stand-in.

The hardest problem is **integration with the client's existing system**. The report shows
that integration breadth is cheap (three adapter shapes cover nearly everything) and that
what no surveyed tool offers is a trustworthy comparison on small task-specific suites.
The question a client brings is **"which LLM or configuration should I use for my task?"**
The jobs, oracles and statistics are the evidence behind that answer.

| # | Decision | Why | Ceiling and upgrade path |
| --- | --- | --- | --- |
| D1 | One local process, one local DuckDB file, bound to `127.0.0.1` by default. **No accounts, no auth, no Cloudflare, no per-user storage.** | The client owns the machine and the network. Access control is theirs (OS, VPN, reverse proxy). | Ponytail: no auth. Ceiling: a shared multi-user host. Upgrade path: sign-in with roles, as the last step (D14). |
| D2 | **A job names a target by id** and never carries an address, key, CA path or request template. Targets come from the config file or from connections saved on the Connect page (since 2026-12-26, WS13). | A job request can never redirect a key. A saved key is never returned, and a changed server asks for it again. | Whoever can open the app can save a connection. Fine while everything is local; roles come with sign-in (D14). |
| D3 | A **target** is a request builder plus a response parser returning one normalized result. Three shapes: OpenAI-compatible, HTTP request template with response extraction, Python callable. | Report section 1: all surveyed frameworks converge on this. Most complaints are about response shape, not transport. | `exec:` argv targets only when a client has no HTTP or Python surface. |
| D4 | Authoring is **YAML config + JSONL datasets, both with a schema version**. Case fields are additive and optional. YAML via PyYAML (`safe_load` only), decided 2026-12-19. | Converged industry format. Keeps today's datasets valid. | CSV stays as it is for spreadsheet authors. |
| D5 | The **CLI gate** is the CI integration: exit codes 0 to 5, `run.json`, JUnit that fails only on gate violations. | Across CI systems the exit code is the only reliable gate. No surveyed tool gates on a statistical test. | More CI recipes only as docs. |
| D6 | **Traces come in as files (OTLP-JSON import) before any live receiver.** | OTel GenAI conventions are still Development status. File import needs no new dependency and works air-gapped. | The live receiver followed in WS9 (2026-12-23) on the same parser, with `opentelemetry-proto` because exporters send protobuf by default. |
| D7 | **One Python wheel with the static Next.js UI bundled**, served by one FastAPI process. Offline wheelhouse with hashes. It sends no telemetry of its own, loads no CDN assets and makes no outbound calls except to configured endpoints. | Competitors need 4 to 8 services or a SaaS control plane. Air-gapped buyers can follow only a single wheel. | Single-file binaries and containers are P2 or Defer. |
| D8 | Statistics unit is the **case, not the attempt**. Verdicts have three outcomes: `improved`/`regressed`, `within_noise`, and `inconclusive` (underpowered). | Wilson over attempts under-covers (87.9% in own simulation). A 30-case suite can only detect differences of about 20 points. | Clustered SE and alpha spending only if clients ask. |
| D9 | **"Which LLM to use"** is a recommendation over the client's candidate targets on their own dataset, from per-case statistics, computed on read and never stored. It may say "no clear winner". | Our data: all four small-model comparisons were not significant. A recommender that names a winner there is wrong. | Cost becomes a criterion once token and cost reporting exists. |
| D10 | A **first-run guide** derives progress from existing data. | No progress table to keep in sync. | Stored state only if steps stop being derivable. |
| D11 | Remove the client-metadata fields (`submitted_by`, `team_name`, `client_name`; `project_name` too) from the job form, API and reports. Keep optional `notes`. | Self-asserted, unused, and meaningless with no accounts. | Decided on 2026-12-23: new databases do not have the columns; existing files keep them, unread, and nothing is dropped. |
| D12 | `model_version` is a **free-form label the user sets per job** (start at 0.01, small bumps for small changes, bigger jumps for bigger ones). Comparing different versions of the same model is allowed; that is the regression use case. Done in 5d1f655. | Version identity from servers is weak (no server returns a weight digest). | A server-reported fingerprint (WS1) is stored beside the label, never instead of it. |
| D13 | DuckDB with one worker stays. | Enough for a single client machine. | Measured on 2026-12-24 with a job running: 25 people at once, half of the requests under 44 ms, no errors (WS11). |
| D14 | **The final product is one server that a team shares** (decided on 2026-12-24). The app holds everything: connections (address, format, key), settings of a target, test sets. `llmrel.yaml` stays for import, export and CI; an entry from the file wins and cannot be changed in the app. This replaces D1 **once sign-in exists**. | A team working on one system is the common case, and editing a file on the server does not fit it. | Order: WS11, trials on other services (WS12), connections saved in the app (WS13), and **sign-in last**, on a product that works. |

**Done**

| Item | Commit |
| --- | --- |
| Per-case pass-rate interval (t-interval over per-case fractions when k >= 2, Wilson fallback) | bd3ace5 |
| Comparison test renamed "exact sign test" (same p-values) | bd3ace5 |
| Per-attempt seeds sent to Ollama and OpenAI-compatible (`seed + attempt_index - 1`) | bd3ace5 |
| User-set `model_version` label on jobs and runs; different versions are comparable | 5d1f655 |
| Comparison logic in `analytics/comparison.py`, paired difference, MDE, `inconclusive` verdict, `tests/test_architecture.py` (WS3) | 97df1a5 |
| Client metadata removed from form, API, board, reports and search; columns kept (WS5) | 97df1a5 |
| Static export served by FastAPI, `pyproject.toml` wheel with the UI, hash-pinned 3.12 lock, DuckDB >= 1.5 (WS0) | f1629e7 |
| `llmrel run` CI gate with exit codes, `run.json`, JUnit and Markdown summary (WS4) | f1629e7 |
| `llmrel.yaml` config with `file:line` errors and JSON Schema, `llmrel run --config`, dataset `status` (WS2) | 4885f52 |
| Targets selected by id from the server-side config: per-target `base_url` and `api_key_env`, config `seed`/`top_p`/defaults on every job (WS1 slice A) | 83f3e7a |
| Target picker in the UI: one target select on New Job with config defaults prefilled, "run with another target" on the job page, a configured second e2e server (WS1 slice B) | 496911f |
| `http` target: JSON body template, path extraction, env-var auth, CA/mTLS, bounded re-sends; raw body, contexts and tool calls stored per attempt (WS1 slice C) | b64156d |
| Server fingerprint and target-definition hash on every real run; "test connection" on New Job (WS1 slices D, E) | 431b853 |

## 2. Layers and module map

Clean architecture here is one rule: **source dependencies point inward**.

| Layer | Packages | May import | Must not import |
| --- | --- | --- | --- |
| Domain (pure) | `models`, `oracles`, `analytics` | stdlib, pydantic, other domain packages | `storage`, `api`, `runner`, `workflow`, `fastapi`, `duckdb`, `pandas`, `httpx` |
| Application | `workflow` | domain, outbound modules | `api`, `fastapi` |
| Inbound adapters | `api` (FastAPI), `cli` | application, domain | `storage`, `runner` (target state) |
| Outbound adapters | `storage` (DuckDB), `runner` (targets), `reporting`, `ingestion` (files, traces) | domain | `api`, `workflow` |

**Ports are functions until a second implementation exists.** `runner/llm_client.py`
already is the target port (mock, Ollama, OpenAI-compatible); the HTTP and Python targets
are further implementations of it.

**Where the code stands (checked 2026-12-14):**

- Domain is clean. `models`, `oracles` and `analytics` import only each other. Comparison
  logic lives in `analytics/comparison.py`; `api/internal.py` loads runs through
  `workflow.get_run_evidence`, the same function the CLI gate uses.
- `tests/test_architecture.py` enforces the table. Its allowlist holds today's known
  violations: `api.internal` imports `storage.db` (database path), `api.routes` imports
  `storage`/`runner`, `reporting.markdown` imports `workflow.service`. The `cli` package has
  none. Delete a line when its import goes.

**One runnable check:** `tests/test_architecture.py` parses imports with `ast` (no new
dependency), enforces the table above, and holds the known violations as explicit
`(importer, imported)` pairs. A new violation fails the test. Removing a violation means
deleting its allowlist line.

**Module map (new or moved files only):**

```
pyproject.toml                         # WS0: hatch build, force-include of the UI bundle, console script
scripts/build_bundle.py                # WS8: offline install bundle
src/llm_reliability_analytics/
  analytics/comparison.py              # WS3: eligibility, case changes, sign test, paired d, MDE (pure)
  analytics/recommendation.py          # WS6: recommend() (pure)
  models/config.py                     # WS2: RunConfig and the job bounds shared with EvaluationJobCreate (source of the JSON Schema)
  runner/http_target.py                # WS1: HTTP template target (result: LLMGeneration raw/contexts/tool_calls)
  runner/python_target.py              # WS1: module:function target
  runner/recorder.py                   # WS9: pass-through to the model server, reads tool calls
  ingestion/config_loader.py           # WS2: YAML loader, file:line errors
  cli/llmrel.py                        # WS0/WS4: llmrel serve, llmrel run (gate)
  ingestion/otlp_json.py               # WS7: OTLP-JSON mapper
  workflow/studies.py                  # WS6: study creation, start, read view, first-run guide
client-app/app/jobs/Guide.tsx          # WS6
client-app/app/advisor/page.tsx        # WS6
```

## 3. Workstreams

Each acceptance criterion must be checked by a runnable test or command.

### WS0: Packaging blockers (P0, done in f1629e7)

**Done** with these deviations from the plan below:

- `/` goes to `/jobs/` from a client page (`app/page.tsx`), not a FastAPI route, so the
  dev setup and the packaged app behave the same.
- Plain `StaticFiles(html=True)` mounted last in `main.py` (`LLM_RELIABILITY_UI_DIR`,
  else the packaged `ui/`); no subclass. Every URL is an exported file (the detail page
  takes `?id=`), so no `index.html` fallback is needed and a missing asset stays 404.
- `pyproject.toml` is the only source of version ranges; `requirements.txt` and
  `requirements-dev.txt` are deleted, and the lock is compiled from `pyproject.toml`.
- No `truststore` (new dependency): httpx honours `SSL_CERT_FILE`. Ponytail: the OS
  trust store is not read automatically. Upgrade path: a `truststore` SSL context.
- DuckDB floor raised to 1.5. On 1.4.4, reopening a file and writing to a table with a
  primary key leaked a 256 KiB block per connection (about 33 MiB per job; the defence
  database reached 530 MiB, 3.8 MiB after `COPY FROM DATABASE`). `tests/test_storage_size.py`
  fails on 1.4.4 and passes on 1.5.6.
- Playwright now runs product mode: one FastAPI process serving the export on port 18000.

**Original plan:**

Without these nothing installs or runs in a locked-down network (report: "four concrete
packaging blockers"). Verified against the code on 2026-12-11.

| Blocker | Current state | Fix |
| --- | --- | --- |
| Static export | `client-app/next.config.mjs` defines `redirects()`; `app/jobs/[jobId]` is a dynamic route | Delete `redirects()`; serve `/` to `/jobs/` from a FastAPI path operation; move the detail page to `/jobs/detail?id=...` with `useSearchParams()` inside `<Suspense>`; set `output: 'export'` and `trailingSlash: true` |
| `apiClient` fallback | `client-app/lib/apiClient.ts` line 3 uses `\|\|`, so an empty base URL falls back to `localhost:8000` | Use `??` so an empty variable means same-origin |
| Serving | FastAPI serves no UI; CORS middleware exists for the two-process dev setup | `api/static_ui.py`: a `StaticFiles` subclass that returns `index.html` on 404 for GET (the report could not confirm `app.frontend()` on the current `fastapi>=0.110` pin). Path operations win over the static mount |
| Lockfile | `requirements.lock` has 0 `sha256` lines and says "Resolved ... Python 3.14.10", while CI targets 3.12 | Regenerate on 3.12 with hashes (`uv pip compile pyproject.toml --extra dev --python-version 3.12 --generate-hashes`) |
| No `pyproject.toml` | Install is `pip install -r` plus an npm build | Add `pyproject.toml` with hatch `force-include` of `client-app/out` (it fails the build when the path is missing; `artifacts` would silently ship a UI-less wheel) and a `llmrel` console script |
| Egress and TLS | Plain `httpx.Client` calls | Default bind `127.0.0.1`. Pass a `truststore` SSL context to the `httpx.Client` calls so corporate roots work. `HTTPS_PROXY`, `NO_PROXY`, `SSL_CERT_FILE` already work through httpx. Do **not** add a `verify=False` switch |

**Acceptance:**
- TestClient: `GET /jobs/` returns HTML, `GET /jobs/detail/` returns HTML, `/health`
  returns JSON, and a missing asset returns 404, not `index.html`.
- `grep -R "cdn\|googleapis\|posthog\|analytics" client-app/out` finds no external host;
  the app sends no telemetry of its own (WS9 only receives a client system's traces).
- `pip wheel .` fails if `client-app/out` is absent; the built wheel contains `index.html`.
- `pip install --require-hashes -r requirements.lock` succeeds in a clean Python 3.12 venv.
- Packaged mode works with `NEXT_PUBLIC_API_BASE_URL=""`. The dev setup with the
  two processes still works.

### WS1: Target adapters and model fingerprint (P1, done)

**Slices.** A: configured targets, backend and CLI (done, 83f3e7a). B: target picker in the UI (done, 496911f).
C: `http` target and the normalized result (done, b64156d). D: fingerprint and E: test connection (done, 431b853).

**Slice A as built** (decided 2026-12-19: config plus built-in fallback):

- The server reads the config named by `LLM_RELIABILITY_CONFIG` (`llmrel serve --config`,
  `llmrel run --config`). No config: the built-in providers work as before, so a first run
  needs no file, and the global OpenAI env path stays as that fallback. Config loaded: every
  job names a `target_id`; the rule lives in one function that create, duplicate and run call.
- `targets[].base_url` is a literal URL (no credentials, query or fragment) and
  `targets[].api_key_env` is an upper-snake-case env-var NAME. This deviates from "base-URL
  env name" in the table below: URLs are literal for `http` targets too, and only secrets
  need the indirection. A target with a `base_url` never receives the global key.
- `defaults.seed` and `defaults.top_p` exist; the config `defaults` fill every job field a
  request leaves out, for API and CLI alike. `top_p` joins the comparison rules (both unset
  is equal).
- Jobs store `target_id`, `seed`, `top_p`; provider and model are copied from the target at
  creation. A job runs, and is retried or copied as it is, only while its target keeps that
  provider and model; moving it takes an explicit `target_id`.
- Targets and defaults are listed by `GET /evaluation-jobs/options` (no new route), never
  with a URL, env name or key. An invalid file returns 503 with the `file:line` reason.
- A per-target system prompt came later, as a setting (WS11).

**Slice C as built** (`http` target; operator reference in `docs/MVP_RUNBOOK.md`):

- `provider: http` with a nested `http:` block (url, method, headers, JSON `body` template,
  `response` paths, `auth`, `ca_bundle`/`client_cert`/`client_key`, `validate_status`). Run mode
  is `real_api`, so it compares with other real runs. Every slot other than
  the built-in ones is a setting with a default value (WS11). Built in: `{{prompt}}`, `{{seed}}`, `{{session_id}}`, `{{temperature}}`, `{{max_tokens}}` (WS12).
- `LLMGeneration` gains `raw`, `contexts`, `tool_calls`; a failing call attaches its generation
  to the error. No `models/target.py`. One nullable column, `test_results.target_result_json`
  (raw cut at 65,536 characters, contexts, tool calls, status code, tries), returned by the traces
  API only with `include_target_result=true` and never in `run.json`. Error text reaches
  `explanation` only for errors that carry a generation, so existing providers store exactly
  what they did before.
- Deviations from the table below: the timeout is the job's `timeout_seconds`; re-sends are
  constants (two, 1 s then 2 s) and never follow a timeout; 401, 403 and 404 stop the run unless
  listed in `validate_status`; a null output is a per-attempt error; a 1 MiB response limit;
  literal headers with credential-like names are refused; TLS paths are absolute and keys
  unencrypted.
- Deferred: the concurrency semaphore (one worker), `token_usage`,
  `finish_reason`, `session_id`, a `retries` key, `Retry-After`, GET and query parameters,
  auth lists, showing `target_result` in the job page (with slice E), a hash of the target
  definition on the run (with slice D).

**Slices D and E as built:**

- `runner/fingerprint.py` probes before the run; the result is stored in the existing
  `test_runs.metadata` JSON (no new column), also when the run fails. It adds `target_sha256`,
  the hash of the target definition without id, version label, settings, recorder and telemetry keys.
  Eligibility is unchanged.
- NIM is not probed: the research did not confirm its `/v1/metadata` fields, so such a server is
  `vllm` if it says so in `/v1/models`, otherwise weak.
- `POST /targets/{id}/check` with an optional prompt; nothing is stored. Existing providers still
  keep no raw body for job attempts.
- Deferred: showing `target_result` in the job page.

**Normalized result.** `output`, `error`, `contexts[]`,
`tool_calls[]`, `token_usage`, `latency_ms`, `finish_reason`, `session_id`, `raw`,
`metadata`. Store the raw body, because shape mismatches are the top failure in every tool
the report examined. The existing `LLMGeneration` in `runner/llm_client.py` is extended
rather than replaced.

**Targets** are defined in the server-side config (WS2) and selected by id.

| Target | Shape | Notes |
| --- | --- | --- |
| `openai_compatible` (exists) | `messages` including system prompt, per-target base-URL **env name**, `seed`, `top_p`, `max_tokens` sent explicitly | Drop the single global `LLM_RELIABILITY_OPENAI_BASE_URL` once targets exist. Strip `reasoning_content` before scoring. |
| `http` (new, P1) | URL, method, headers, body template with `{{prompt}}` slot; extraction by a small JSONPath subset for `output`, `contexts`, `tool_calls`; bearer, API-key header, basic auth from env names; CA bundle path and mTLS paths; timeout; retry only on 429, network errors and 502/503/504 with backoff; `validate_status` (default 2xx only); per-target concurrency semaphore | **No user-supplied code is executed on the server.** A shape mismatch error names the expected shape and quotes a snippet of the received body. Falsy values (`0`, `""`) are kept, not dropped. Secrets are referenced by env-var name and never persisted resolved. |
| `python` (done) | `module:function(prompt, options)` returning text or a dict with `output`, `contexts`, `tool_calls` | Runs in the tester's process: trusted local code from the client's own config. No `context` argument, because a case has nothing to put in it. The job timeout is enforced from a thread, which cannot stop the call itself. |

Ponytail: JSONPath subset (dotted keys and array indices). Ceiling: filters and
expressions. Upgrade path: a JSONPath library only when a client's response shape needs it.

**Fingerprint.** The "model identity" of a run is the user's `model_version` label (D12)
plus what the server can tell us. Probe `/v1/models` `owned_by` to guess the server kind,
then the native endpoint: Ollama `/api/tags` (`digest`, `quantization_level`), vLLM
`/version` and `/v1/models` `root`, llama.cpp `/props`, NIM `/v1/metadata`. Store
`{server_kind, server_version, model_as_sent, response_model, digest, quantization,
context_len}` on the run, marked **weak** when only `/v1/models` is reachable. Probe
failures are recorded, never fatal.

**Acceptance:**
- A fake local HTTP server test runs a job through the `http` target with a body template
  and extraction, and records contexts and the raw body.
- Tests: a response shape mismatch gives the "expected ... received ..." error; a
  `0` output is kept; 401 and 500 fail without retry on 401 and with bounded retry on 503;
  the base URL and key are never read from a request payload.
- `GET /targets` (or the existing `/models` route extended) lists target ids and kinds and
  never returns a key or a URL with credentials.
- A "test connection" action shows the raw response beside the extracted fields.
- The fingerprint is stored with `weak=true` when only `/v1/models` answered.
- Done: per-attempt seed on Ollama and OpenAI-compatible (bd3ace5); `seed` and `top_p`
  from the config, per-target endpoint and key, and the "missing env var fails naming the
  key" check (slice A). The `http` target forwards the seed only if its template contains
  a `{{seed}}` slot.
- Known engine caveat to document: seed is not a determinism guarantee on batching
  servers (vLLM and llama.cpp differ in their defaults), so the noise floor is measured
  with repeats.

### WS2: Config and dataset schema (P1, done in 4885f52)

**Done** with these deviations from the plan below:

- Keys only for what the runner does today: targets `{id, provider, model, model_version}`,
  `defaults` `{temperature, max_tokens, repeat_count, timeout}`, datasets `{id, path,
  version, limit}`. `seed`, `top_p` and env-name secrets moved to WS1 (the runner reads one
  global env and hard-codes seed 42, so the keys would do nothing); `run.concurrency`
  dropped (parallel provider calls are out of scope). Unknown keys are rejected, so WS1 adds
  keys without breaking version-1 files.
- Loader in `ingestion/config_loader.py` (file reading is an outbound adapter). It also
  rejects duplicate YAML keys, which `safe_load` silently overwrites. `models/config.py`
  holds the job bounds as `Annotated` types that `EvaluationJobCreate` reuses.
- Schema from `llmrel schema` (no separate script), committed as `docs/llmrel.schema.json`;
  `docs/llmrel.example.yaml` carries the modeline. Tests keep both in sync.
- `llmrel run --config` replaced `--job`; `--target` and `--dataset` pick entries and may be
  omitted when there is one. Relative dataset paths resolve against the config file.
- Rows gain only `status`, the one field with a consumer. `messages`, `context`, `tags`,
  `provenance` and a dataset `schema_version` wait for their consumers (WS1, WS7).
- Fingerprint uses `exclude_none=True`; it keeps `None` values inside `metadata`, and the
  bundled dataset hashes are frozen in `tests/test_dataset_status.py`.
- Reading the config server-side came with WS1 slice A.

**Original plan:**

- **Config:** `llmrel.yaml` with `version: 1`, `targets`, `defaults` (`temperature`,
  `top_p`, `max_tokens`, `seed`, `repeat_count`, `timeout`), `datasets`, and `run`
  (`concurrency`, `repeat`). Secrets are env-var **names**. The loader (`config.py`)
  rejects unknown keys and an unknown `version`, and its errors name the file, key and
  line.
- **Schema:** `models/config.py` is the single source. A script writes
  `docs/llmrel.schema.json` from it for the `yaml-language-server` modeline.
- **Dependency:** PyYAML is not in `pyproject.toml` today. Add it (`yaml.safe_load`
  only). Ponytail: no Jinja templating beyond `{{prompt}}` and `{{seed}}` substitution
  by plain string replace. Ceiling: conditional templates. Upgrade path: Jinja2
  `SandboxedEnvironment` with `StrictUndefined`.
- **Dataset rows:** JSONL with a `schema_version` header line or file-level field
  (default 1 when absent, so every existing file stays valid). Additive optional fields:
  `messages` (alternative to `prompt`), `context: list[str]`, `expected_answer: str |
  list[str]`, `tags`, `status: draft|approved|archived`, `provenance: {kind, ref}`. Add
  the fields in the order they are needed; start with `messages`, `context`, `tags`,
  `status`, `provenance`. `assertions` with weight and threshold and the pre-scoring
  `extract` step are Defer until a client needs them; `oracle_type` stays.
- **Fingerprint fix (do in the same commit as the first new optional field):**
  `create_job` hashes `[case.model_dump(mode="json") ...]` (`workflow/evaluation_jobs.py`
  line 219). Switch to `model_dump(mode="json", exclude_none=True)`. No current
  `TestCase` field defaults to `None`, so every existing hash stays unchanged.
- Only `approved` cases (and legacy rows with no status) enter a job snapshot.

**Acceptance:**
- A test freezes an existing bundled dataset and asserts its `dataset_sha256` equals the
  value computed before the change, after the new optional fields exist.
- A config with an unknown key, an unknown version or a missing env var fails with a
  message naming the key.
- `docs/llmrel.schema.json` is regenerated by a test and compared to the committed file.
- A `draft` case is excluded from a job snapshot; a legacy row without `status` is kept.

### WS3: Statistics and architecture check (P0, done)

**Done:** per-case pass-rate interval, sign-test rename, per-attempt seeds (bd3ace5).
Steps 1-3 and 6 below in 97df1a5, with two deliberate deviations:

- The verdict still comes from the exact sign test (step 4 not built). The permutation
  test gains about 6 points of power at 30 cases and would change every published p-value.
  Ponytail note in `analytics/comparison.py`; upgrade when a client needs the power.
- Holm (step 5) moves to WS6: `/internal/metrics/compare` takes exactly two runs, so there
  is no family of comparisons until the advisor ranks several candidates.
- Inconclusive rule as built: changed in WS10 part 2, where it is described.

**Original plan:**
1. Move `_eligibility`, `_case_changes`, `sign_test_exact` and the real-mode constants from
   `api/internal.py` to `analytics/comparison.py` unchanged. `api/internal.py` keeps the
   route and data loading. Existing tests pass untouched.
2. Create `tests/test_architecture.py` as described in section 2.
3. **Paired difference** `d_i = (c_B,i - c_A,i)/k`, with `d_bar +/- t(n-1) * sd(d_i)/sqrt(n)`.
4. **Sign-flip permutation test** on `d_i` (exact when 20 or fewer nonzero `d_i`, otherwise
   10,000 flips with a fixed seed; `p = (1 + #{T* >= T_obs})/(B + 1)`).
5. **Holm adjustment** across the pairwise comparisons when more than two candidates exist.
6. **MDE and `inconclusive`:** `(z_{alpha/2} + z_beta) * sd(d_i)/sqrt(n)`. The verdict is
   `inconclusive`, not `within_noise`, when the MDE exceeds the effect the user set
   (default 10 points) or fewer than 6 cases differ. The response states roughly how many
   cases would detect that effect (report table: about 120 to 160 at k = 3 for 10 points).
7. All-k McNemar appears only as a separately labelled "pass^k reliability" comparison, and
   only if a client asks (Defer otherwise).

Ponytail: i.i.d. cases, no clustering. Ceiling: suites with template families, where the
interval is too narrow. Upgrade path: clustered paired SE (Miller Eq. 8) or permutation by
cluster.

**Acceptance (runnable):**
- `sign_test_exact(6, 0) == 0.03125`, `(5, 0) == 0.0625` (existing unit test kept).
- When every case is 3/3 or 0/3, the per-case interval is wider than the attempt-level
  Wilson interval (unit test).
- A table-driven test: 30 cases with 4 discordant cases give `inconclusive`; a clear
  improvement on 60 cases gives `improved`; identical runs give `within_noise` from 29 cases on.
- `python -m pytest tests/test_architecture.py` passes, and fails when a domain module
  imports `storage` (a test inserts a fixture violation).
- Defence deck and cheat-sheet labels use "exact sign test" and the per-case intervals, or
  carry the caveat. Done when the owner confirms the deck.

### WS4: CLI gate (P0, done in f1629e7)

**Done** in `cli/llmrel.py` with these deviations from the plan below:

- Shipped with `--job job.json`; WS2 replaced it with `--config llmrel.yaml`.
  `--min-effect` passes through to `compare_runs`.
- `--junit-items` not built; per-case outcomes are in `run.json`.
- No retries and no cache, because `run_job` has neither; exit 3 covers a failed run.
- Runbook has GitHub, GitLab, Jenkins and Azure snippets (the last two not run on real servers).
- Added after WS4: `flaky_cases` in the report (per-case flip rate: the chance that two repeats
  disagree) and `datasets[].quarantine`, case ids that run and are reported but count in neither gate.

**Original plan:**

`llmrel run --config llmrel.yaml [--baseline baseline/run.json] --out run.json --junit
llmrel-junit.xml --summary-md llmrel-summary.md [--junit-items FILE] [--min-pass-rate X]
[--fail-on-inconclusive]`. It reuses `create_job` and `run_job`; the CLI does not
re-implement them, and it is an inbound adapter that calls `workflow`. For this to hold,
`cli/run.py` opens its own database file (the offline CLI rule in the README applies: stop
the API server first). `--db` defaults to a file next to the config.

| Code | Meaning |
| --- | --- |
| 0 | Gate passed; also **inconclusive** unless `--fail-on-inconclusive` (emitted as JUnit `<skipped message="inconclusive: ...">`) |
| 1 | Significant regression versus the baseline beyond the tolerance, or `--min-pass-rate` violated |
| 2 | Interrupted (SIGINT) |
| 3 | Runtime or infrastructure error (endpoint unreachable, error rate over budget). "Could not measure" never exits 0 |
| 4 | Usage or config error, missing baseline, or case-id overlap with the baseline below tolerance. Argparse's default exit 2 for usage errors is mapped to 4 explicitly |
| 5 | Empty dataset or no comparable cases |

This scheme is a proposal from the report (it mirrors pytest, plus an explicit
inconclusive outcome), not an existing standard.

- `run.json` has a `schema_version`, per-case outcomes keyed by stable case id, the dataset
  hash, the fingerprint, the statistics and the decision.
- JUnit: the gating file contains **failures only for gate violations**. Test case names are
  unique, stable and under 512 characters. The decisive numbers go in `failure@message` and
  the body, and are repeated in testcase `system-out`. Per-case results go to the optional
  `--junit-items` file.
- Baseline: a `run.json` file (a CI artifact or a committed file). Comparison uses the same
  eligibility rules as `/compare`.
- Retry only infrastructure errors, never semantic failures. Record cache hits.
- The same decision logic backs the UI (`analytics/comparison.py`); the CLI does not
  duplicate it.

**Acceptance:** a test per exit code, run as a subprocess against a mock target: 0 pass,
0 inconclusive, 1 regression (using `mock-failing` against a `mock-baseline` baseline), 3
unreachable endpoint, 4 bad flag and missing baseline, 5 empty dataset. A JUnit test
checks that a passing run with failing cases contains no `<failure>`. Document GitLab,
Jenkins, GitHub and Azure snippets in `docs/MVP_RUNBOOK.md` (P1).

### WS5: Remove client metadata (P0, done in 97df1a5)

- **Client:** remove the "Client metadata" section from `/jobs/new`; remove the job-board
  owner column; search placeholder says it searches model, dataset and notes.
- **API:** remove `submitted_by`, `team_name`, `client_name` and `project_name` from
  `EvaluationJobCreate` and responses. Pydantic ignores unknown fields, so old clients
  keep working. Search matches model, dataset version, job id prefix and notes.
- **Reports:** drop the four lines from the Markdown and client-report job context.
- **Storage:** new databases no longer have the columns; old ones keep them and still open (D11).
- **Files touched today (grep):** `storage/db.py`, `storage/evaluation_job_repository.py`,
  `workflow/evaluation_jobs.py`, `reporting/markdown.py`, `client-app/lib/types.ts`,
  `client-app/app/jobs/new/page.tsx`, `jobs/page.tsx`, `jobs/[jobId]/page.tsx`,
  `compare/page.tsx`, `lib/ui-regressions.test.cjs`.
- Coordinate with the in-flight `model_version` change: both touch the job form and the
  workflow; do this after it lands.

**Acceptance:** a request carrying the old fields succeeds and stores none of them;
`grep -rn "submitted_by\|team_name\|client_name\|project_name" src client-app/app
client-app/lib` finds only `storage/` column definitions and migration code; fixtures in
the API, workflow, i18n and export tests are updated; the client test passes.

### WS6: Model/config advisor and first-run guide (P1, done)

**Done**, with these deviations from the plan below:

- `POST /studies` stores drafts only and `POST /studies/{id}/start` queues them, so the exact
  number of calls is shown before anything is sent.
- Pairwise p-values come from the exact sign test (the verdict test everywhere else since
  WS3), Holm-adjusted. There is no permutation test.
- Retrying a failed or canceled candidate rejoins the study and replaces the old job. Retrying
  a completed one does not, so a study cannot be re-run until it wins.
- A study refuses fewer than 2 repeats, duplicate candidates, and mock mixed with real.
- The guide's `read_result` step is a link without a state; reading is not recorded.
- The CLI runs a study when the config has two or more targets and no `--target`. Gate flags
  then need `--target` (exit 4).
- The page is `/advisor`; config `datasets` also appear in the UI dataset lists (their `limit`
  applies in the CLI only).

**Advisor.** A **study** is one comparable job per candidate on one frozen dataset. The
candidates are targets from the config (or one target with different settings, each under
its own `model_version` label). The client's own dataset is the input; there is no bundled "task
profile" catalog (the client's task is the task). The curated dataset is only the demo.

- Reuse `duplicate_job(source, provider, model)` so jobs are comparable by construction.
  Ponytail: group jobs with a nullable `study_id` column on `evaluation_jobs`, no
  `model_studies` table. Ceiling: study-level settings and notes. Upgrade path: a table.
- Defaults: `repeat_count` 3 (at least 2); temperature hint "use the temperature you will
  use in production". Show the total number of calls (cases x repeats x candidates) before
  starting, because they go to the client's systems.
- `analytics/recommendation.py`, pure: `recommend(candidates, alpha=0.05)`.
  1. Per-case score `m_i = c_i/k`; primary metric is the mean with the per-case interval;
     pass^k shown beside it; latency secondary.
  2. Leader is the highest mean; ties go to higher pass^k, then lower p95.
  3. Pairwise paired difference and sign-flip permutation p-value (WS3) for the leader
     against each other candidate, Holm-adjusted.
  4. Verdict: `clear_winner` (significantly better than all others and 30 or more cases),
     `top_tier` (the candidates not significantly worse, listed with observed latency),
     `insufficient_evidence` (a difference of 10 points is not ruled out, or failed calls decide).
  5. Output: verdict, ranking table, one plain-language "why" per candidate (for example
     "fails 3 of 5 JSON cases with `json_parse_error`"), links to jobs and compare pages.
- Fewer than 30 cases is labelled `preview` and cannot be `clear_winner`.
- API: `POST /studies`, `GET /studies`, `GET /studies/{id}` (the recommendation is computed
  on read). CLI: `llmrel run --config` with two or more targets prints the same verdict.
- Client: a short form (pick candidates, dataset, repeat, temperature), progress while
  running, then the verdict card and table linking to existing job and compare pages.

**First-run guide (D10).** A checklist at the top of `/jobs` (also the empty state), not a
modal. Steps derive from the data: `demo_run` (a completed job exists; button runs
`mock-baseline` on the curated dataset), `read_result`, `configure_target` (at least one
non-mock target is configured; links to the integration doc, no UI form because targets live
in server-side config), `real_run` (a completed job on a non-mock target), `ask_advisor`.
"Dismissed" is the only stored state, in the browser (`localStorage`). Ponytail: browser-only
dismissal. Ceiling: it returns on another browser. Upgrade path: a server flag. Strings in
`client-app/lib/i18n.ts` and `src/llm_reliability_analytics/i18n.py` (EN and RU). Steps are a
list of buttons with completion stated in text.

**Acceptance:**
- `recommend` table tests: a clear winner; a tie; too few differing cases; a preview
  dataset; three candidates where Holm changes the verdict; a candidate with a failed job.
- Workflow test with mock models: `mock-failing` ranks last with a significant gap;
  `mock-baseline` against `mock-noisy` is `top_tier` or `insufficient_evidence`.
- One Playwright journey: new user, demo run, guide step done, dismiss, gone after reload;
  and one for a study over two mock targets reaching the verdict card.

### WS7: OTLP-JSON trace import (P2, done)

**Done**, with these deviations from the plan below:

- CLI only (`llmrel import-traces FILE --out drafts.jsonl`). Drafts are corrected and
  approved in the written file, or in the app after uploading it as a test set (WS11).
- `provenance` is a new optional `TestCase` field and also holds the traced model. Existing
  dataset hashes do not change.
- Spans with `gen_ai.prompt*` count as LLM spans even without `gen_ai.operation.name` (older
  instrumentors omit it), and content on span events is read too.
- Multi-turn conversations become one labelled text until cases have a `messages` field.
- Tested on fixtures built from the published attribute names, not on a real exporter's output.

`ingestion/otlp_json.py` reads an OTLP-JSON document or a Collector file-exporter JSONL
with stdlib `json`, and turns LLM spans into **draft** cases.

- Maps both vocabularies (`gen_ai.*` and OpenInference), first match wins, per the report's
  field table. Span selection: `gen_ai.operation.name` in `chat`, `text_completion`,
  `generate_content`; `openinference.span.kind = LLM`; vLLM `llm_request`.
- The observed answer is stored as a draft `expected_answer` with `status: draft` and
  `provenance: {kind: "trace", ref: "<traceId>/<spanId>"}`; it needs human approval
  (WS2 lifecycle).
- A span without content is reported with a message naming the content-capture env var
  (the spec and the shipped Python instrumentor use different names; document both).
  Exporters default to `http/protobuf`; document `OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json`
  or a Collector in front.
- Surface: an API route and a CLI subcommand that take a server-side file path (the same
  rule as datasets today), never a payload URL.

Ponytail: the file import reads JSON only. The live receiver with protobuf was built in WS9.

**Acceptance:** fixtures for `gen_ai.*` (new and old `gen_ai.prompt` names) and
OpenInference spans produce cases with the right prompt, answer, model and provenance; a
content-less span gives the env-var message; imported cases are excluded from a job until
approved.

### WS8: Distribution (P2, bundle done)

**Done** in `scripts/build_bundle.py`, with these deviations from the plan below:

- Targets are linux-x86_64, linux-aarch64 and macos-arm64. No Windows: `main.py` uses `fcntl`.
- The wheel now ships the built-in datasets. Before, the demo and every preset failed outside a
  repository checkout.
- The Python SBOM is written from the wheels' own metadata and the UI SBOM by `npm sbom`, so
  there is no new tool. The project itself has no licence declared yet.
- No container image and no signing: both wait for a client that asks (signing needs a key that
  the owner holds).
- Acceptance run on 2026-12-22: `INSTALL.txt` followed in `python:3.12-slim` with
  `--network none` and a non-root user; the UI served and the demo job completed.

Per-platform wheelhouse (`pip download --only-binary=:all: --platform ... --python-version
3.12`), `SHA256SUMS`, CycloneDX SBOM (Python and npm), and an `INSTALL.md` section in the
runbook with `pip install --no-index --find-links ./wheelhouse --require-hashes`. Check
DuckDB wheel availability per target (reported gap: arm64 on older glibc). No DuckDB
extensions are used, so nothing downloads at run time. Optional `python:3.12-slim`
non-root image, `docker save`, key-based cosign.

**Acceptance:** an offline install in a clean container with networking disabled starts the
app and runs the demo job.

### WS9: Connecting without an adapter

The adapter was the hardest part of a trial with an open source agent system (28 lines of code
to report its steps). Three layers, each optional and on top of the one before:

| Layer | What the client does | What it shows | Drawbacks |
| --- | --- | --- | --- |
| 1. Answers | Names the address and shape of their API | Final answer | Right answers for wrong reasons stay hidden |
| 2. Recorder (**done**) | Points their system's model address at the tester | Tools the model asked for | Test copy only; no sources, no tools the code starts itself, no proof a tool succeeded; model calls fail while the tester is off |
| 3. Telemetry (**done**) | Points the OpenTelemetry export they already have at the tester | Tools that ran and documents retrieved, as the framework reports them | Needs OpenTelemetry in their system; plain-code tools and searches leave no span; each attempt waits for the export; attribute names still change |

**Recorder (done).** `recorder_upstream` on `http` and `python` targets, `/recorder/<target id>` on
the same server, and for the length of a run in `llmrel run`. Attempts run one at a time, so no run
id is needed. Ceiling: a shared test system, or an agent that goes on after a timeout. Upgrade
path: a run id in the model address.

**Connection screen (done).** `/connect` opens when no system is configured and no demo has run,
and from the menu later. It shows the three layers as switches, each with what it adds and its
drawback, saves the connection (WS13) or writes it as `llmrel.yaml` text, gives the recorder address and the telemetry settings to copy,
and checks which layers really deliver (answer, model calls, telemetry spans, tool calls, sources)
with a question of the user's choice.

**Live telemetry (done).** `telemetry_wait` on `http` and `python` targets and
`/telemetry/<target id>/v1/traces` on the same server (and in `llmrel run`), OTLP/HTTP as protobuf
or JSON. Executed tools and retrieved documents are read in the OpenInference, GenAI and
OpenLLMetry names; target-reported steps win, then telemetry, then the recorder. Decided on
2026-12-23: `opentelemetry-proto` is a dependency, because the standard exporters send protobuf.
Tried on a real LangGraph agent with two instrumentors; its hand-written search leaves no
retriever span, so its sources stay unseen. Ceiling: attempts are matched by arrival time, so a
late batch or a shared system mixes attempts, and single text arguments have no name. Upgrade
path: send a `traceparent` header and match trace ids; take argument names from the model's
request.

Not planned: kernel-level tracing (needs root and Linux), agent protocols (A2A, AG-UI) until a
client uses one.

### WS10: Fixes from the outside reviews of 2026-12-23

**Part 1, no score changes (done).**

- A refused dataset names the line, the case id, the field and the reason of the first 10 bad rows.
  `difficulty` is optional, because nothing reads it.
- `api/local_only.py`: the API answers only to loopback host names and `LLM_RELIABILITY_ALLOWED_HOSTS`,
  and refuses changing requests from another website. This is not access control (D1 stands).
- Requests that wait for a run (`?wait=true`) use the same single worker as all others, so one run at a
  time is always true.
- The job list no longer carries the frozen cases of every job.
- `json_schema` never fetches a remote `$ref`; such a rule fails as `invalid_oracle_config`.
- `/docs` is off, because it loads scripts from the internet (D7); `/openapi.json` stays.

**Part 2, what a result means (done; decided on 2026-12-23).** All four change results, so they came
together under `grading_rules` 3. Old runs are graded again from their saved answers to compare them.

- `exact_match` demands the whole answer. Containment passed "It is definitely not Paris", so it is now
  the case's choice (`allow_substring_match`). A wrong fail is visible and easy to fix; a wrong pass is not.
- One rule for `within_noise` in the comparison and the advisor: the 95% interval lies inside
  `min_effect`. With fewer than 6 changed cases the interval is the exact bound on the share of changed
  cases, so an unchanged run needs 29 cases. In a simulation with 100 cases, a real 10-point drop is
  called noise about 3% of the time (before: 16%), and an unchanged system is `inconclusive` 23% of the
  time (before: 8%).
- A failed answer that stopped at the token limit is `cut_off`. The defaults are 512 tokens and 120 s, the
  limits 32,768 tokens and one hour, because models that reason first need both.
- Every provider sends a request again after 429, 502, 503, 504 or a dropped connection
  (`runner/resend.py`). A verdict that changes without the cases that still have failed calls is
  `inconclusive`. The CI gate fails when either verdict is `regressed`: a dead server must not pass.
- The gate message says how small a drop the suite can show and how many cases it needs.
- Ceiling: the bound counts a case as fully changed when one repeat changed, so it is wide for many
  repeats. Upgrade path: a permutation interval on the per-case differences.

**Part 3, a time limit for patterns, and cleanup (done).**

- A pattern of a case (`regex_match`, `composite_rule`, `pattern` in a JSON schema) stops after 1 second
  and fails as a rule that cannot be used. Python's `re` has no such limit, so one pattern could block
  every job and the whole server; the `regex` package has one and reads the same syntax. Checked on the
  bundled patterns and saved answers: the same match in all 97,130 searches.
- Ceiling: `patternProperties` in a JSON schema has no limit, and nested exact repeats such as
  `((a{999}){999}){999}` still need gigabytes of memory.
- `requirements.lock` holds only what the tool needs (28 packages) and is also the package list of the
  offline bundle; `requirements-dev.lock` adds the test tools. CI tests Python 3.12 and 3.14.
- `word_overlap` has one default threshold, 0.6, everywhere.
- Results no longer carry `error_taxonomy` and `critical_error_flag`, and a run no longer keeps a second
  copy of its cases: nothing read them. Old databases keep the columns; nothing is dropped.

### WS11: Groundwork for the shared server (D14, done)

Three things had to exist before a shared server makes sense.

- **Storage for several people (c0539e7).** The database schema is checked once per file, not before every
  query, which cost about 26 ms each time. The full check still runs at startup and at the start of a run.
- **Settings (d2c1c34).** A target declares settings with default values: a system prompt and named
  values. A job may change them and keeps the full set it used, so a prompt can be tried without touching
  the file. An `http` target puts them into its body as `{{name}}`; a `python` target gets
  `options["settings"]`. `/compare` names the target, model, version label and settings that differ, and for the
  same target also the server version, model file and target definition. Settings are visible in the browser, so a key never belongs there.
- **Test sets (589cea3).** Table `test_sets` (name, version, cases, note). A save always adds a version and
  never changes an old one; it names the newest version it knows, so two people cannot overwrite each other.
  A job refers to `set:<name>@<version>` in `input_path` and still keeps its own frozen copy. Cases come from
  an upload (JSONL or CSV), a copy of a dataset, the editor on `/tests`, or a job whose rules were corrected.
  A set is refused when a row is invalid or a grading rule cannot be used; drafts are kept and do not run.
- Ceilings: a set cannot be renamed or deleted; nobody is named as the author of a version until sign-in
  exists; CI reads files, so a set is downloaded for it; the custom dataset path still reads any `.jsonl` or
  `.csv` the server can read, which must be limited before other people get access.

### WS12: Trials on other services (done)

Until now one outside system was tried (WS9). Before anything else is built, the tool is connected to
several self-hosted services of different kinds, chosen because people use them and not because they fit.

- Every service is connected with the README and the Connect page only, as a new user would do it.
- It has to be **at least on par** with an established tool: the same service, questions and rules also go
  through promptfoo. Compared are what it takes to connect, and whether the verdicts match answers read by hand.
- Every service also gets one deliberate change for the worse, which Compare has to find.
- What fails is fixed at its cause. The fixes are then tried on services that were not part of the first round.

**Round 1 (2026-12-25).** All three were connected through `llmrel.yaml` alone, without code.

| Service | Verdicts that differ from a reading by hand | The change for the worse |
| --- | --- | --- |
| AnythingLLM 1.21 (documents) | 2 of 98 here, 2 of 98 in promptfoo | Wrong prices in the documents: found with 17 price questions, inconclusive with 16 mixed ones |
| Open WebUI 0.14 (chat with documents) | 30 of 252 here (false failures, mostly source marks read as numbers), 19 of 252 in promptfoo (false passes) | Inconclusive with 18 mixed questions |
| n8n 3.7 (agent with tools) | None of 76 differ between the two tools | Wrong prices: found with 16 price questions |

What it showed, and what changed (`grading_rules` 4):

- A system that remembers the conversation answered later questions from earlier ones: `{{session_id}}` is new for every attempt.
- `[1]` after an answer was read as its number: source marks are skipped, and `7900` finds "7,900" and "7 900".
- Compare said nothing had changed when the documents had: it now counts the cases whose replies show other sources, and otherwise says that it only sees the target, model and settings.
- The temperature of a job never reached most systems, and nothing said so: `{{temperature}}` and `{{max_tokens}}` exist, and the page names what is not sent.
- Smaller: `[*]` in response paths, `extra_body` for model servers, a header for the key and defaults for settings on the Connect page, links from Compare to the answers, sources and the raw reply on the job page, no `datasets` needed for the app.
- A mixed set of 16 to 18 questions is too small to show a change that touches a few of them. The app says "inconclusive" and how many it needs; it does not guess.

**Round 2 (2026-12-26).** Other services, connected on the Connect page alone. Each got the same 16 mixed
questions and 16 price questions, twice (Rasa: 18 of its own, three times). No verdict read by hand was wrong.

| Service | Verdicts where promptfoo differs | The change for the worse |
| --- | --- | --- |
| LiteLLM 1.115 in front of llama.cpp (model servers) | 2 of 32 (JSON in a code block failed) | Wrong prices in the system prompt: found, 12 of 16 cases |
| Rasa 3.6 (bot without a model, list of messages) | 11 right answers failed ("4,900", "7 900") | Wrong texts: found, 10 cases; an improved bot too, 6 cases |
| Flowise 3.1 (chain with memory, agent with tools) | 2 of 32, the same JSON | Wrong prices: found, 12 cases; one conversation for all questions changed 11 of 16 answers |
| Langflow 1.14 (flow behind a deep path) | 1 garbled answer passed | Wrong prices: found, 12 cases |
| Letta 0.16 (agents with lasting memory) | 2 of 64, the same JSON | Wrong prices: found, 12 cases |
| Dify 1.21 (chat, documents, streaming agent) | 2 of 64, the same JSON | Only the documents inside Dify changed: found, 11 cases, and the page says that the sources changed |

What it showed, and what changed (`grading_rules` 5, `step_rules` 2):

- "7 900" and "49 000" were read as their last three digits: digits grouped with spaces are one number.
- Dify's agents answer only as a stream: a streamed reply is read as a list of events.
- Agents that used no tool leave the field out, which counted as unknown: `missing_is_empty` says that it means none.
- Compare says when every answer stayed the same, and shows only the lines of a long prompt that differ.
- promptfoo connects to all of these too; it needs a line of JavaScript where a reply is a list or a stream.

Known limits: an address with a query string (`?api-version=`) is refused, and a conversation that has to be
opened by an extra request needs a `python` target.

### WS13: Connections saved in the app (done)

Decided on 2026-12-26: everything is local for now, so saving has no lock; limits for other people belong
to the last stage. The key is kept in the app's database.

- The Connect page saves what it used to write as text: table `connections`, one target per row, checked by the
  same loader as `llmrel.yaml`. It works at once, without a restart. Saved systems can be changed and deleted;
  finished jobs keep their results.
- The key has its own column. It is never returned, printed, exported or stored with a job, and
  `[redacted]` replaces it in stored replies. Leaving the field empty keeps it, but only for the same server.
- Built-in models stay available beside saved connections. With a config file a job must name a target, and the
  file wins over a saved connection with the same name.
- The text for `llmrel.yaml` stays on the page: that is the export, for CI and git.
- Ceilings: the key is plain text in the database file; a definition written by hand through the API can hold
  fields the form does not show, and saving the form drops them; fields such as `extra_body` or a CA file need the config file.

## 4. Order of work

| Priority | Work | Depends on |
| --- | --- | --- |
| Done | WS3 statistics remainder and `test_architecture.py` (97df1a5) | none |
| Done | WS0 packaging blockers (f1629e7) | none |
| Done | WS4 CLI gate (f1629e7) | WS3 (decision logic) |
| Done | WS5 remove client metadata (97df1a5) | |
| Done | WS2 config and dataset schema (4885f52) | none |
| Done | WS1 target adapters and fingerprint (83f3e7a, 496911f, b64156d, 431b853) | WS2 |
| Done | WS6 advisor and first-run guide | WS1, WS3 |
| Done | CI recipes in the runbook, quarantine list, per-case flip rate | WS4 |
| Done | WS7 OTLP-JSON import | WS2 (`status`) |
| Done | WS8 offline bundle | WS0 |
| Done | `python` target | WS1 |
| Done | WS9 recorder | WS1 |
| Done | WS9 connection screen | WS9 recorder |
| Done | WS9 live telemetry (protobuf and JSON) | WS7 |
| Done | WS10 part 1: review fixes that change no score (7110fd4) | |
| Done | WS10 part 2: strict exact match, cut-off answers, failed calls, one noise rule (ce39099) | WS3, WS4 |
| Done | WS10 part 3: a time limit for patterns, a lock file without test tools, unused columns removed | |
| Done | WS11 groundwork: storage for several people, settings, test sets (c0539e7, d2c1c34, 589cea3) | |
| Done | WS12 trials on nine other services, and fixes for what they showed | WS11 |
| Done | WS13 connections saved in the app | WS12, open question 8 |
| Last | Deployment for a team: sign-in with roles, who may save a connection, protection of the saved keys, which server files a dataset path may read; only then one server for a whole team | all of the above |
| Defer | `exec` target; container image and signing; a declared licence | client demand |
| Defer | Emitting OTel spans and `gen_ai.evaluation.result`; LLM-judge oracles, red-team generation, logprob metrics; single-file binaries; SSO; Bradley-Terry ranking; SARIF; all-k McNemar | client demand |

## 5. Out of scope

- isolation between several client companies on one server, Cloudflare
- hosting or serving models; recommending models the client has not configured
- executing user-supplied code strings in the server (the Python target runs a module the
  client's own config names, in the client's own process)
- LLM-judge scoring, red-team generation, logprob metrics
- emitting spans, single-file binaries
- billing, token and cost reporting (so cost is not an advisor criterion yet)
- Postgres, parallel provider calls

## 6. Open questions (only what is genuinely undecided)

1. **Python target in the first release?** Decided on 2026-12-22: yes, built; `exec` waits for a
   client that needs it.
2. **Where does the baseline for the gate live by default?** *Recommended:* a committed
   `baseline/run.json`, reviewable like code; a main-branch CI artifact is the zero-file
   alternative and is documented too.
3. **Old columns and tables.** Decided on 2026-12-23: the code and new databases drop what nothing
   uses; existing files keep it, unread, because deleting it saves almost no space.
4. **Effect size that makes a result "inconclusive".** Decided on 2026-12-23: 10 points by default
   (`--min-effect`). It takes about 100 cases to show a drop that small.
5. **Grading rules.** Decided on 2026-12-22 and built: JSON that is only one Markdown code block
   passes unless `strict_output` is set; keywords match from the start of a word; free text gives
   its last number, with a per-case `decimal_comma`; `curated_realistic_v2` accepts any plain
   refusal. Every run records `grading_rules`, so runs graded by older rules are not comparable.
   `exact_match` became strict on 2026-12-23 (WS10 part 2).
6. **Correcting rules after a run.** Decided on 2026-12-22 and built: a case's rule is edited on
   the job page, tried on the saved answers and saved as a new job (`regraded_from`), and
   `/compare` can grade one run by the rules of the other. Ceiling: one case per save in the
   client. Since 2026-12-24 the corrected rules can be saved back into the test set of the job (WS11).
   Upgrade path: the endpoint already takes several edits.
7. **Grading steps.** Decided on 2026-12-22 and built: `tools_required`, `tools_forbidden`,
   `tools_in_order`, `sources_required` and `sources_forbidden` in a case's metadata, checked
   beside its text rule (`oracles/steps.py`). Steps a target does not report fail as
   `steps_not_recorded`. Ceiling: one prompt per case, and one call can satisfy several
   required entries. Upgrade path: cases with several turns.
8. **Should the connection screen get a Save button?** Decided on 2026-12-26 and built (WS13): yes, without
   a lock while everything is local, with the key in the app's database.
