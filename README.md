# LLM Reliability Analytics

Test your own LLM system on your own machine, and find out whether a change made it better, worse, or whether you cannot tell yet.

You give it test cases with known answers. It runs them several times against a local model, an OpenAI-compatible server, your own HTTP API or a Python function, grades every attempt with fixed rules, and keeps the evidence. It never sends your data anywhere except to the endpoints you configure.

![A study that ranks two local models, with the verdict on top and a confidence interval for each](docs/images/study.png)

*A real study: Llama 3.2 1B and Qwen2.5 0.5B on Ollama, 30 cases, 3 repeats each. Both pass about half of the attempts, and 30 cases cannot say which one is better; the compare page estimates that about 220 cases are needed to show a 10-point difference.*

**Contents:** [What it does](#what-it-does) · [Tour](#tour) · [Quick start](#quick-start) · [First evaluation](#first-evaluation) · [Your own test sets](#your-own-test-sets) · [Connect your own system](#connect-your-own-system) · [Choose between models](#choose-between-models) · [Gate a CI pipeline](#gate-a-ci-pipeline) · [Dataset format](#dataset-format-and-graders) · [Metrics](#metrics-and-comparisons) · [Operations](#operations) · [Limits](#limits) · [Development](#development)

## What it does

- **Tests whole systems, not only models.** Targets can be Ollama, any OpenAI-compatible server (vLLM, LM Studio, OpenRouter), a RAG service or agent behind your own JSON API, or a Python function.
- **Tries a change before you ship it.** Run the same cases with another model, system prompt or setting, and see what changed next to what it did to the results.
- **Keeps your test cases in the app**, with a version for every save.
- **Repeats every case** and separates "passes every time" from "passes sometimes".
- **Compares runs honestly.** You get confidence intervals, an exact paired test and one of four verdicts: improved, regressed, within noise (a difference that matters is ruled out), or inconclusive. Runs with different test cases, grading rules or run parameters (such as temperature or repeats) are refused, with the reason.
- **Recommends a model** from 2 to 10 candidates, or says the evidence is too thin.
- **Shows why something failed:** prompt, raw answer, expected answer and grader decision for every attempt.
- **Gates CI** through exit codes and JUnit XML.
- **Turns production traces into draft test cases** (OpenTelemetry, OTLP-JSON).
- **Works offline.** One process serves the UI and API and stores everything in one DuckDB file. An install bundle covers machines without internet access.

Grading is deterministic: exact match, keywords, numbers with a tolerance, JSON Schema, regular expressions, word overlap and combined rules. No second LLM acts as a judge.

> **Security:** there is no login and no access control. Keep the server on `127.0.0.1`, for trusted users of that machine only. Other websites open in your browser cannot use it: the server answers only to its own host names and refuses changes that come from another site.

## Tour

### Job result

The pass rate and its 95% confidence interval come first, then the weakest categories, failure types and unstable cases. Failed attempts, grader traces and exports follow below.

![Job page with the pass rate, its interval, categories and failure types](docs/images/job.png)

### Compare two runs

The verdict is on top, and **What Changed** lists the target, model, version label and settings that differ. For two runs of the same target it also lists what the server reports about itself, such as its version or the model file, and it counts the cases whose replies used other sources or whose answers did not change at all. Long prompts show only the lines that differ. The right-hand chart shows the difference between the runs; the shaded zone marks differences too small to matter.

![Compare page with the verdict, both pass rates and the difference](docs/images/compare.png)

### Jobs and new job

| Jobs, with the first-run guide | New job |
| --- | --- |
| ![Jobs list with first steps](docs/images/jobs.png) | ![New job form](docs/images/new-job.png) |

The UI is in English and Russian, and works on a phone-sized screen:

<img src="docs/images/phone.png" alt="Job page on a phone" width="260">

## Quick start

You need Linux or macOS (on Windows, use WSL), Python 3.12 or newer (tested on 3.12 and 3.14), and Node.js 22 or newer with npm to build the UI. Run from the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
npm --prefix client-app ci
env NEXT_PUBLIC_API_BASE_URL="" npm --prefix client-app run build
.venv/bin/python -m pip install --no-deps -e .
env LLM_RELIABILITY_UI_DIR=client-app/out .venv/bin/llmrel serve
```

Open [http://127.0.0.1:8000/jobs/](http://127.0.0.1:8000/jobs/). The API description (OpenAPI) is at [/openapi.json](http://127.0.0.1:8000/openapi.json). Data is stored in `data/reliability.duckdb`; set `LLM_RELIABILITY_DB_PATH` to use another file.

**No internet on the target machine?** On a connected machine with `uv` and the setup above, run `.venv/bin/python scripts/build_bundle.py`. It writes one archive with every package, checksums, SBOMs and install steps. See [Offline bundle](docs/MVP_RUNBOOK.md#offline-bundle).

**Opening a database from an older version?** If the server asks for a legacy timezone, follow the [migration procedure](docs/MVP_RUNBOOK.md#legacy-timezone-migration).

## First evaluation

1. On **Jobs**, press **Run the demo on a mock model** in *First Steps*. It needs no model and takes seconds.
2. For a real model, open **New Job** and pick a provider and model. With Ollama, run `ollama pull <model>` first.
3. Keep at least 2 repeats: `pass^k`, `pass@k` and unstable cases need them. At temperature 0 the repeats are nearly identical, so use the temperature you run in production.
4. Press **Create and Run**. The dataset is frozen into the job, so later edits to the file do not change the result.
5. On the finished job, open **Run it again with a change**. It starts with the values of this job; change the model, the system prompt or another setting, and press **Create Comparable Draft**. Run the copy, then press **Compare with Source**.

Providers available without a config file:

| Provider / model | What it is |
| --- | --- |
| `mock-baseline`, `mock-noisy`, `mock-failing` | Built-in stand-ins for trying the tool: mostly right, unstable, and always erroring. |
| `ollama` / `local` | Ollama at `127.0.0.1:11434`. |
| `openai_compatible` | Any `/chat/completions` server, set by `LLM_RELIABILITY_OPENAI_BASE_URL` and `LLM_RELIABILITY_OPENAI_API_KEY` on the server. |

Bundled datasets: a curated set of 30 realistic cases (`data/raw/curated_realistic_v2.jsonl`), a 20-case smoke set, a 300-case set and a small adversarial set.

## Your own test sets

Results are only as useful as the questions. Open **Test Sets** and start from a file, from a copy of a bundled dataset, or from a question you write there.

![A test set with one case open: question, rule, expected answer, options, category and status](docs/images/test-set.png)

A CSV needs four columns. This one works as it is (save it as UTF-8; a semicolon as separator is fine):

```csv
category,prompt,expected_answer,oracle_type
refunds,How many days do I have to return an item? Answer with the number only.,14,exact_match
refunds,Can I return a used item? Start with yes or no.,^\W*no\b,regex_match
```

- **Every save adds a version** and never changes an old one. A job names the version it used and keeps its own copy, so an old result always shows the questions it was run with. To bring an old version back, open it and save it.
- **Nobody overwrites a colleague.** If someone saved a newer version while you were editing, your save is refused and your text stays on the page.
- **Mistakes show up when you save**, not in the middle of a run: a missing field, a repeated id, or a rule that cannot be used, such as a broken pattern or a number rule without a number. Drafts are kept, but do not run until you mark them ready.
- **Give your cases an `id`** when you plan to upload the file again. Without one, each upload makes new ids.

All fields and grading rules: [Dataset format and graders](#dataset-format-and-graders).

## Connect your own system

The first start opens the **Connect** page (also in the menu). Describe your system, choose what the tester may see and save it; no file and no restart is needed. The last step checks what really arrives: the answer, model calls, tool calls and sources. New Job, Advisor and the test runs then offer the saved system beside the built-in models.

![Connect page: the saved connections, how a system is reached, the request it expects, and where the answer and the sources are in its reply](docs/images/connect.png)

**Where the key goes.** A key you type is kept in the tester's database file and sent only to the address you saved it with. The page never shows it again, and asks for it again when the address changes to another server. In the file it is plain text, so treat the file and its backups like the key itself.

**In a file instead**, for CI or to keep the settings in git: the page also writes the text of an `llmrel.yaml`, where a key is only the name of an environment variable. A longer example, and how to start the server with it:

```yaml
version: 1
targets:
  - id: vllm
    provider: openai_compatible
    model: meta-llama/Llama-3.1-8B-Instruct
    base_url: http://gpu-box:8000/v1
    api_key_env: VLLM_API_KEY            # the NAME of an environment variable, never the key
  - id: support-rag                      # your own JSON API
    provider: http
    model: support-rag
    settings: {top_k: 5}                 # defaults; a job can use other values
    http:
      url: https://rag.internal.example/api/v1/ask
      body: {question: "{{prompt}}", session: "{{session_id}}", top_k: "{{top_k}}"}
      response: {output: answer, contexts: chunks}   # for a list of messages or a streamed reply: "[*].text"
      auth: {type: bearer, token_env: RAG_API_TOKEN}
  - id: support-agent                    # no API: a Python function in my_adapter.py next to this file
    provider: python
    model: support-agent
    python: {callable: "my_adapter:answer"}
defaults: {repeat_count: 3, temperature: 0.2}
datasets:                                # only for `llmrel run`; test sets kept in the app need no entry
  - {id: support, path: support_cases.jsonl}
```

```bash
env LLM_RELIABILITY_UI_DIR=client-app/out .venv/bin/llmrel serve --config llmrel.yaml
```

With a file, every job uses one of its targets or a saved connection, and an entry of the file wins over a saved one with the same name. **Test connection** sends one prompt and shows the raw reply. A failing provider fails the job; it never falls back to a mock.

- **If your system remembers a conversation, send `{{session_id}}`** in its session field: every attempt then starts a new one. With a fixed value (in many systems also with none) earlier test questions influence later answers, and results look unstable or wrong. If your system accepts only its own ids, leave the field out when that starts a new conversation, or turn its memory off for the test.
- `{{seed}}`, `{{temperature}}` and `{{max_tokens}}` send the values of the job. Without a slot your system uses its own, and New Job says so.
- **Settings** are what you want to vary: a system prompt, `top_k`, a switch. The connection gives the names and defaults, New Job shows a field for each, and the job saves the full set it used. Model servers always take a system prompt. Everyone who can open the page can read settings, so never put a key there.
- `python` targets run your code inside the tester, with its permissions. They get the settings in `options["settings"]` and a new conversation id in `options["session_id"]`.
- A chat application with an OpenAI-style address can be connected as `openai_compatible`; fields it needs besides the usual ones go in `extra_body`. If it adds its own documents, connect it as `http` instead, so the tester can read the sources.
- A request is sent again, up to twice, when the server is overloaded or drops the connection (`http`, `ollama` and `openai_compatible`), so point agents with side effects at a test environment. The waiting counts as latency for `http` and `openai_compatible`.

Every option: [annotated example](docs/llmrel.example.yaml), [JSON Schema](docs/llmrel.schema.json) for editor completion, and the runbook on [`http`](docs/MVP_RUNBOOK.md#http-targets-your-own-api) and [`python`](docs/MVP_RUNBOOK.md#python-targets-no-http-api) targets.

## Choose between models

Open **Advisor**, tick 2 to 10 candidates and press **Prepare Study**. A candidate can also be the same system with other settings, for example two system prompts. It shows how many calls it will make before anything is sent. The result is one of:

| Verdict | Meaning |
| --- | --- |
| Clear winner | Significantly better than every other candidate, on 30 cases or more |
| Top group | These candidates cannot be told apart by a difference that matters; choose by latency or cost |
| Not enough evidence | At least one difference is unresolved. The table says why: add cases or repeats, or fix failed calls |

From the command line, run `llmrel run` without `--target`. Method: [Choosing between models](docs/MVP_RUNBOOK.md#choosing-between-models-studies).

## Gate a CI pipeline

```bash
llmrel run --config llmrel.yaml --target support-rag --out run.json \
  --baseline baseline/run.json --min-pass-rate 0.8 --junit llmrel-junit.xml
```

A real failing gate looks like this (`mock-failing` against `mock-baseline`):

```text
llmrel: exit 1: baseline-regression: regressed: 26 cases worse, 0 better, sign test p=0.0, mean difference -0.867 (95% CI -0.996 to -0.738); 30 cases had failed calls (baseline 0, candidate 90): regressed with these cases, inconclusive without them
```

**How small a drop can it catch?** A gate on 30 cases only shows drops of about 20 points: in a simulation of real 10-point drops it caught about a quarter with 30 cases, three quarters with 100 and nearly all with 200. An inconclusive gate says how many cases it needs, and passes unless you add `--fail-on-inconclusive`.

**Failed calls** fail the gate when they alone make the run look worse, so a server that stops answering never passes. The message shows the result with and without them.

| Exit code | Meaning |
| --- | --- |
| 0 | Passed, or inconclusive (use `--fail-on-inconclusive` to fail instead) |
| 1 | Significant regression, or pass rate below the minimum |
| 2 | Interrupted |
| 3 | The run failed, for example an unreachable endpoint |
| 4 | Usage or config error, or a baseline that cannot be compared |
| 5 | Empty dataset or no results |

The accepted `run.json` becomes the next baseline. Known unstable cases can be quarantined: they still run, but do not decide the gate. Recipes for GitHub Actions, GitLab CI, Jenkins and Azure Pipelines are in the [runbook](docs/MVP_RUNBOOK.md#ci-gate).

### See tool calls without an adapter

If your system does not report which tools it called, let its model calls pass through the tester. Name your model server in the target:

```yaml
  - id: support-agent
    provider: http
    model: support-agent
    recorder_upstream: http://127.0.0.1:11434   # the model server your system uses today
    http: {url: "http://127.0.0.1:9000/ask", body: {question: "{{prompt}}"}, response: {output: answer}}
```

Then change one setting in your system, the address of its model: `http://127.0.0.1:8000/recorder/support-agent` (add `/v1` for OpenAI-style clients). Requests and replies pass through unchanged, and tool calls are read from Ollama chat, OpenAI chat completions and OpenAI responses, streamed or not.

- Use a test copy of your system that nobody else is using during a run: every model call that arrives during an attempt counts for that attempt.
- Your system depends on the tester while it points at it. When the tester is stopped, its model calls fail.
- It sees the tools the model asked for, not whether they succeeded, and not which documents were used. Tools your own code starts without the model asking are not seen, so a `tools_forbidden` rule can pass wrongly for them.
- API keys pass through and are never stored.

Details: [runbook](docs/MVP_RUNBOOK.md#the-recorder-tool-calls-without-an-adapter).

### See what ran from your system's telemetry

If your system already produces OpenTelemetry traces (most agent frameworks have an instrumentation package), let it send them to the tester during a test. Add one line to the target:

```yaml
  - id: support-agent
    provider: http
    model: support-agent
    telemetry_wait: 10   # seconds to wait after each answer for the traces
    http: {url: "http://127.0.0.1:9000/ask", body: {question: "{{prompt}}"}, response: {output: answer}}
```

Then set these in a test copy of your system (the Connect page writes them for you):

```bash
OTEL_TRACES_EXPORTER=otlp
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:8000/telemetry/support-agent/v1/traces
OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf
OTEL_BSP_SCHEDULE_DELAY=500
```

The tester reads the tools that really ran, with their arguments, and the documents a retriever returned. It understands the OpenInference, OpenTelemetry GenAI and OpenLLMetry names.

- It sees only what your framework reports. A search written as plain code leaves no trace, so its sources stay unknown and source rules fail as `steps_not_recorded`. A tool written as plain code counts as not called, so a `tools_forbidden` rule can pass wrongly for it. Check with a question that needs each: the Connect page shows what arrived.
- Use a test copy that nobody else is using: everything that arrives during an attempt counts for that attempt.
- After each answer the tester waits for the next batch of traces, at most `telemetry_wait` seconds. The wait is not counted as latency.
- With the recorder also on, telemetry decides the tool calls.
- Arguments are as the framework records them. A LangChain tool with a single text argument reports it as `input`.

Details: [runbook](docs/MVP_RUNBOOK.md#live-telemetry-tools-and-sources-from-opentelemetry).

## Dataset format and graders

Test cases come from a [test set](#your-own-test-sets) in the app, or from a `.jsonl` (one JSON object per line) or `.csv` file on the server. Both use the fields below. Relative paths are resolved as-is first, then under `data/raw/`, `data/adversarial/`, and `data/`.

### Fields

| Field | Required | Type / Values | Notes |
| --- | --- | --- | --- |
| `prompt` | Yes | `string` | Input prompt sent to the model. |
| `expected_answer` | Yes | `string` | Reference answer, `\|\|`-separated alternatives, keyword list, regex, or JSON schema string. |
| `category` | Yes | `string` | Grouping label for per-category pass rates (e.g. `factual_qa`, `numeric_reasoning`). |
| `oracle_type` | Yes | Grader name (table below) | Selects the deterministic grader for this case. |
| `id` | Optional | `string` | Stable case identifier; auto-generated UUID if omitted or blank. |
| `difficulty` | Optional | `easy` \| `medium` \| `hard` | A label for you; no metric uses it. |
| `metadata` | Optional | JSON object (JSON string in CSV) | Grader-specific options (defaults to `{}`). |
| `dataset_version` | Optional | `string` | Defaults to `"v1"`. In a test set it is always the name and version of the set, such as `Refunds v2`. |
| `test_source` | Optional | `regression` \| `trace_replay` \| `adversarial` \| `synthetic` | Defaults to `"regression"`. |
| `status` | Optional | `draft` \| `approved` \| `archived` | Only `approved` rows and rows without a status enter a job. |
| `provenance` | Optional | `{"kind": "trace", "ref": "<traceId>/<spanId>", "model": "..."}` | Written by `llmrel import-traces` (see the [runbook](docs/MVP_RUNBOOK.md#test-cases-from-production-traces)). |

A file with an invalid row is refused, and the message names the line, the field and the reason.

Example JSONL row:

```json
{"id": "math_01", "category": "numeric_reasoning", "difficulty": "easy", "prompt": "Compute 24 - 13. Output ONLY the number.", "expected_answer": "11", "oracle_type": "numeric_tolerance", "metadata": {"tolerance": 0.0, "strict_output": true}}
```

### Graders (`oracle_type`)

| `oracle_type` | How it grades | Common `metadata` options |
| --- | --- | --- |
| `exact_match` | Ignores whitespace, casing and punctuation in any alphabet, then the whole answer must equal the expected one; numbers are compared as numbers (`$1,234` is `1234`). An answer inside a sentence fails as `format_violation` unless `allow_substring_match` is set. Symbols are ignored, so `C++` equals `C`: use `regex_match` when they matter. | `allow_substring_match`, `valid_answers`, `number_tolerance`, `partial_threshold`, `partial_as_correct` |
| `keyword_match` | Checks whether normalized keywords appear in the normalized output, from the start of a word (`refund` finds "refunded", `ip` does not match "description"; `7900` also finds "7,900" and "7 900") (reads `metadata.keywords`, or comma/`\|\|`-separated `expected_answer`). | `keywords` (list), `mode` (`"all"` default or `"any"`), `threshold` |
| `numeric_tolerance` | Reads the output as a number, or takes the last number in it (`1,234.5`, `7 900` and `7,900` are one number each; source marks such as `[1]` are skipped), and passes when `\|actual - expected\| <= tolerance`. | `tolerance` (default `0.0`), `decimal_comma` (`true` reads `1 234,5` and `1.234,5`), `strict_output`, `valid_answers` |
| `json_schema` | Parses the output as JSON (also when it is only one Markdown code block, unless `strict_output` is set) and validates against a JSON Schema from `metadata.schema` (or JSON in `expected_answer`). | `schema` (JSON Schema object or JSON string) |
| `regex_match` | Searches the answer for patterns from `metadata.valid_patterns` or `\|\|`-separated `expected_answer`, in Python syntax plus classes like `\p{L}` (a letter of any alphabet). A pattern that runs longer than 1 second is stopped and fails as `invalid_regex_pattern`. | `valid_patterns` (list), `mode` (`"any"` default or `"all"`), `ignore_case` (default `true`), `strict_patterns` (default `true`) |
| `word_overlap` | Jaccard token-overlap score against expected answer(s). Replaces `semantic_similarity` (`semantic_similarity` and `semantic_match` remain accepted as backward-compatible aliases). | `similarity_threshold` (default `0.6`), `valid_answers` |
| `composite_rule` (alias: `custom`) | Combines required keywords, forbidden keywords, and regex constraints; all active rules must pass. | `must_contain` (list), `forbidden_keywords` (list), `regex_constraints` (list), `ignore_case` |

### Grading options

- **`\|\|` alternatives in `expected_answer`**: Split into multiple acceptable answers for `exact_match`, `numeric_tolerance`, `word_overlap`, `regex_match`, and `composite_rule` (or pass `metadata.valid_answers` as a list).
- **`strict_output: true`**: Demands only the answer. In `numeric_tolerance`, anything other than a bare number fails as `format_violation`; in `json_schema`, a Markdown code block around the JSON fails. `exact_match` always demands only the answer.
- **`allow_substring_match: true`**: `exact_match` also accepts the expected answer anywhere in the text. "It is definitely not Paris" then passes for `Paris`, so use it only when the prompt cannot ask for the answer alone.
- **`tolerance`**: Absolute numeric tolerance on `numeric_tolerance` (e.g. `0.01`).
- **`keywords`**: Explicit list of required keywords for `keyword_match`.
- **`schema`**: JSON Schema object (or JSON string) for `json_schema`.
- **`valid_patterns`**: Explicit list of regex strings for `regex_match`.

**Ask for a form you can check.** A number rule reads the last number, so "7900 tenge, valid for 30 days" is read as 30. End the question with "Answer with the number only", or use `keyword_match` with `7900` when the system answers in sentences. The job page shows which number was read.

### Grade the steps, not only the answer

An agent can give the right answer by guessing, or a good answer from a document the user may not see. Add step rules to the `metadata` of any case; the text rule and the step rules must both pass:

```json
{"oracle_type": "numeric_tolerance", "expected_answer": "290",
 "metadata": {"tools_required": [{"name": "lookup", "args": {"key": "pro_annual_price"}}],
              "tools_forbidden": ["refund"], "sources_forbidden": ["salaries.md"]}}
```

- **`tools_required`, `tools_forbidden`**: tool names, or a name with the arguments that matter; other arguments of the call are ignored. A handoff to another agent counts when your system reports it as a tool call.
- **`tools_in_order: true`**: the required tools must be called in the listed order; other calls may come between.
- **`sources_required`, `sources_forbidden`**: names of retrieved documents, matched as a whole name or the end of a path.
- To grade the steps alone, use `composite_rule` with an empty `expected_answer`.

Tool calls come from the [recorder](#see-tool-calls-without-an-adapter), from [telemetry](#see-what-ran-from-your-systems-telemetry), or from an `http` or `python` target that returns `tool_calls`; sources come from telemetry or a target that returns `contexts`. If they are not known, the case fails as `steps_not_recorded`; it never passes unchecked. A system that reports its steps wrongly is graded wrongly.

### Fix a rule after a run

A case can fail because its rule is wrong, not the answer. On the job page, open a failed attempt or a trace and choose **Change how this case is graded**. **Try on Saved Answers** shows what the new rule decides without calling the model; **Save as New Job** keeps the result as a separate job and leaves the original unchanged. **Keep these test cases as a test set** saves the corrected rules: as the next version of the set the job used, or as a new set. **Download Test Cases .jsonl** gives you the same as a file, for example for CI.

Two runs are compared only when they were graded by the same rules, so `/compare` can grade the saved answers of one run with the rules of the other. A run graded by an older version of the tester is brought up to date the same way. Correct a rule because it is wrong, not because a model failed it: rules fitted to one model's answers no longer measure anything.

### Test cases from production traces

```bash
llmrel import-traces traces.jsonl --out data/raw/from_traces.jsonl
```

This reads an OTLP-JSON export and writes one **draft** case per LLM call. Upload the file under **Test Sets** to correct the drafts in the app. Drafts are ignored until you correct the expected answer, choose a grader and set `status` to `approved`: a trace holds what the model said, not what is right. See the [runbook](docs/MVP_RUNBOOK.md#test-cases-from-production-traces).

## Metrics and comparisons

Headline metrics are disaggregated with no composite score:
- **Pass rate** — accuracy over all attempts, shown with a 95% confidence interval in `/compare`: a per-case t-interval when every case has 2+ repeats (Wilson over cases if that collapses), Wilson over attempts for single-attempt runs.
- **pass^k** — share of unique cases where *every* one of `k` attempts passed (consistency).
- **pass@k** — share of unique cases with *at least one* passing attempt (capability ceiling).
- **Schema pass rate** — pass rate on `json_schema` attempts only.
- **Latency p50 and p95** — paired with `latency_sources` (mock latency is simulated, not a real benchmark).
- **Unstable cases** — cases that passed some repeats and failed others, each with its flip rate.

`pass^k` and `pass@k` require `k >= 2` attempts per case (otherwise `N/A`).

Run comparison (`/compare`) counts the cases whose pass count changed and applies an exact two-sided sign test (`alpha = 0.05`). It also reports the mean per-case difference with a 95% interval: a t-interval, or an exact bound on the share of changed cases when fewer than 6 changed. The verdict:

- `improved` or `regressed`: the sign test is significant.
- `within_noise`: not significant, and the whole interval is smaller than the difference you care about (`min_effect`, default 10 points). With no changed case this takes at least 29 cases.
- `inconclusive`: everything else. The page says which difference this many cases can show and about how many you need. A result that changes when the cases with failed calls are left out is also inconclusive.

The backend refuses non-comparable runs (HTTP 409) when frozen dataset hash/version, evaluation mode, per-case grader configuration, temperature, max tokens, repeat count, timeout, seed, top_p, or case coverage differ. Provider may differ only when both runs are real executions (`ollama` vs `openai_compatible`); comparing mock against real is refused.

## Operations

- **Single writer & async execution:** Do not run multiple uvicorn workers or `--reload` during evaluations. The API acquires a per-database lock before schema init and restart recovery. `POST /evaluation-jobs/{job_id}/run` returns HTTP 202 and schedules execution on an in-process single worker thread; the client polls for progress. Appending `?wait=true` waits for the result (used by tests and the queue CLI); the run still takes its turn on the same thread.
- **Frozen snapshots:** Job creation validates and freezes the normalized case snapshot (after limit/version resolution) and records `dataset_sha256`. Later edits to source files do not affect existing jobs, retries, or duplicates.
- **Crash & cancel safety:** Each scored attempt is persisted incrementally to DuckDB. A graceful API shutdown stops the in-flight run after its current attempt (`canceled` with partial evidence) and leaves waiting jobs queued; after a hard kill, startup marks interrupted runs `failed`.
- **Oracle provenance:** Runs without recorded per-case grader configuration are `research_only` and excluded from comparisons. Read `measurement_notes`, `schema_case_count`, `schema_attempt_count`, and `latency_sources` alongside headline metrics.
- **Exports:** CSV exports all stored failed attempts with quoted fields and spreadsheet-formula neutralization (no 5,000-row cap). JSON includes `failed_case_total` and a labeled `failed_cases_sample`. Exports during an active run contain only evidence persisted so far.
- **Queue CLI:** For scripted batch draining over HTTP, the queue CLI calls `POST /evaluation-jobs/process-queue?wait=true` in enqueue order, skipping claim conflicts without failing later jobs:

```bash
env PYTHONPATH=src LLM_RELIABILITY_API_BASE_URL=http://127.0.0.1:8000 .venv/bin/python -m llm_reliability_analytics.cli.process_queue --max-jobs 5 --poll-interval-seconds 3 --iterations 20
```

Environment variables, backup and restore, and failure recovery are in the [runbook](docs/MVP_RUNBOOK.md).

## Limits

- One machine, one server process, trusted local users. There is no login. One server for a whole team is [planned](docs/PRODUCT_DIRECTION_SPEC.md), and sign-in is its last step.
- A test set cannot be renamed or deleted yet.
- One evaluation runs at a time, in the order queued.
- Graders are rules. Open-ended quality such as tone or helpfulness is out of reach unless a rule can express it.
- An answer is limited to 32,768 output tokens per attempt (512 unless you change it). A failed answer that stopped at the limit is labelled `cut_off` when the server reports it, which `http` and `python` targets do not.
- The curated set is small. Use it to try the tool, and decide on your own cases.
- Only the Linux x86-64 offline bundle has been installed and run. For Linux ARM64 and macOS on Apple silicon, only the availability of the packages was checked.
- The `http` and `python` targets and the trace import are covered by automated tests, but have not yet been used with a third-party production system.
- The project has no declared licence yet.

## Development

Run the API and the UI with hot reload in two terminals:

```bash
env LLM_RELIABILITY_DB_PATH="$PWD/data/reliability.duckdb" .venv/bin/python -m uvicorn llm_reliability_analytics.main:app --app-dir src --host 127.0.0.1 --port 8000 --workers 1
```

```bash
env NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000 npm --prefix client-app run dev -- --hostname 127.0.0.1
```

Then open [http://127.0.0.1:3000/jobs](http://127.0.0.1:3000/jobs). Tests use temporary databases:

```bash
.venv/bin/python -m pip install -r requirements-dev.lock
.venv/bin/python -m pytest -q             # Python
npm --prefix client-app test              # client units
npm --prefix client-app run test:e2e      # browser journeys, desktop and phone (needs Playwright's Chromium)
```

`requirements.lock` pins the packages the tool needs, with hashes; `requirements-dev.lock` is the same plus the test tools. Version ranges live in `pyproject.toml`, and the command that regenerates each lock is in its header (`requirements.lock` first).

| Path | Responsibility |
| --- | --- |
| `client-app/` | Next.js UI, exported as static files and served by the API process |
| `src/llm_reliability_analytics/api/`, `cli/` | HTTP routes and the `llmrel` command |
| `src/llm_reliability_analytics/workflow/` | Job lifecycle, studies and evaluation runs |
| `src/llm_reliability_analytics/runner/`, `oracles/` | Calls to the systems under test, and graders |
| `src/llm_reliability_analytics/analytics/`, `reporting/` | Metrics, statistics and exports |
| `src/llm_reliability_analytics/storage/` | DuckDB schema, persistence and migrations |
| `scripts/build_bundle.py` | Offline install bundle |
| `tests/`, `client-app/e2e/` | Python and browser tests |
| `data/` | Bundled datasets and local databases (databases are not committed) |

More: [Runbook](docs/MVP_RUNBOOK.md) · [Architecture](docs/ARCHITECTURE.md) · [Product spec](docs/PRODUCT_DIRECTION_SPEC.md)
