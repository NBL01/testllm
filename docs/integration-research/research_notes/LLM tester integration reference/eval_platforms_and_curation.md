# LLM observability/evaluation platforms: integration models, self-hosting, and trace -> dataset -> regression-test curation

Research date: 2026-12-11. Sources are official docs or GitHub unless flagged. Items tagged **[unverified this session]** come from prior knowledge of the APIs and were not re-fetched. Re-check them before quoting.

## Langfuse: SDK, OTel ingestion, datasets/experiments, self-hosting, license, air-gap

### Takeaway
Langfuse is the closest match for a self-hosted design to borrow from and to interoperate with. It is MIT outside the `ee/` folders. It ingests standard OTLP/HTTP at `/api/public/otel`. Its dataset items carry `source_trace_id`/`source_observation_id`, and the experiment runner takes a plain keyword-only `task(*, item)` callable. The catch is its footprint: the self-hosted stack has 4 data stores (Postgres, ClickHouse, Redis/Valkey, S3/blob).

### Cited Findings
**Architecture and self-hosting (docs label "v4")**
- Components: Langfuse Web (`langfuse/langfuse`, UI + APIs) and Langfuse Worker (`langfuse/worker`, "processes events asynchronously"). There is also an optional AI Gateway (`langfuse/ai-gateway`). Data stores: PostgreSQL (transactional), Redis/Valkey (cache + queue), ClickHouse (traces, observations, scores) and S3/blob (raw events + multimodal attachments). — [Langfuse self-hosting](https://langfuse.com/self-hosting)
- Deployment: Docker Compose is for local use and testing ("single VM without high availability, scaling, or backups"). For production: Kubernetes (Helm), AWS, Azure, GCP, plus community options Render and Railway. Releases are tagged semver on GitHub. — [Langfuse self-hosting](https://langfuse.com/self-hosting)
- Air-gap: "Internet access is optional". Langfuse "can be deployed within a VPC or on-premises in high-security environments", and the LLM API can run in the same or a peered VPC. — [Langfuse self-hosting](https://langfuse.com/self-hosting)
- EE features need a license key. Examples marked (EE): Organization Creators, Instance Management API, UI Customization. — [Langfuse self-hosting](https://langfuse.com/self-hosting)
- License: code in `ee/`, `web/src/ee/`, `worker/src/ee/` and `packages/shared/src/server/ee/` falls under `ee/LICENSE`. Everything else is "MIT Expat". — [Langfuse LICENSE](https://raw.githubusercontent.com/langfuse/langfuse/main/LICENSE)

**OTel ingestion**
- OTLP endpoint `/api/public/otel` (traces: `/api/public/otel/v1/traces`). Self-hosted v3.22.0+ serves it at `localhost:3000`. Only OTLP over HTTP (JSON or protobuf) is supported; **gRPC is not**. — [Langfuse OTel](https://langfuse.com/integrations/native/opentelemetry)
- Headers: `Authorization: Bearer sk-lf-...`, `langfuse-project-id: <id>`, and `x-langfuse-ingestion-version: 4`. Without the last header, data can lag up to 10 minutes. — [Langfuse OTel](https://langfuse.com/integrations/native/opentelemetry)
  ```bash
  OTEL_EXPORTER_OTLP_ENDPOINT="https://<host>/api/public/otel"
  OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer sk-lf-...,langfuse-project-id=<id>,x-langfuse-ingestion-version=4"
  ```
- Attribute mapping: `langfuse.*` attributes take precedence, e.g. `langfuse.trace.name`, `langfuse.session.id`, `langfuse.observation.input/output`, `langfuse.observation.model.name`, `langfuse.observation.usage_details`, `langfuse.environment`. GenAI semconv maps as `gen_ai.prompt`→input, `gen_ai.completion`→output, `gen_ai.request.model`/`gen_ai.response.model`→model, `gen_ai.usage.*`→usage, `gen_ai.conversation.id`→session. Langfuse also accepts OpenInference `input.value`/`output.value` and MLflow `mlflow.spanInputs`/`mlflow.spanOutputs`. — [Langfuse OTel](https://langfuse.com/integrations/native/opentelemetry)

**SDK instrumentation** **[unverified this session]**
- Python: `from langfuse import observe, get_client`. Decorate functions with `@observe()`, or `@observe(as_type="generation")` for LLM calls. In SDK v3+ the Python SDK is built on OpenTelemetry. There are drop-in wrappers such as `from langfuse.openai import openai`. Reference: [Langfuse Python SDK docs](https://langfuse.com/docs/observability/sdk/python/overview).

**Datasets**
- Dataset item fields: `input` (any JSON), `expected_output` (optional), `metadata` (optional), `source_trace_id`/`source_observation_id` (link back to the production trace/observation), `id` (passing an existing id upserts), and `status` (`"ARCHIVED"` excludes the item from future runs). — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- Python: `langfuse.create_dataset(name=..., description=..., metadata=...)` and `langfuse.create_dataset_item(dataset_name=..., input=..., expected_output=..., metadata=...)`. A `/` in a name creates folders. — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- Optional JSON Schema validation on `input`/`expectedOutput`; invalid items are rejected. — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- Versioning: every item add, update, delete or archive creates a new dataset version. GET accepts a `version` timestamp, so you can read the dataset "as of" a point in time. Schema changes are not versioned. — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- CSV upload with column mapping to `input`/`expected_output`/`metadata` (text and JSON only). — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)

**Trace -> dataset curation (UI)**
- Single item: on a trace, open the observation's "Add to" menu → "Dataset". The dialog prefills input and output, with the output as the expected output. — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- Batch: in the Observations table, select rows → Actions → "Add to dataset". Fields are mapped with JSON paths or custom objects. Batches run in the background, allow partial success, and log failures. Progress shows under Settings → Batch Actions. — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- Annotation queues: each queue requires score configs (the scoring dimensions). Traces, observations or sessions are added in bulk (Actions → "Add to queue") or one at a time ("Annotate"). Reviewers score each item and click "Complete + next". Queues are also manageable via the API. The page also mentions "corrected outputs". It does not say whether queue items flow into datasets. — [Langfuse annotation queues](https://langfuse.com/docs/evaluation/evaluation-methods/annotation-queues)

**Experiments (Python SDK v4 / JS v5 era)**
```python
from langfuse import Evaluation
def my_task(*, item, **kwargs):            # item: dict (local data) or DatasetItem (.input)
    return call_app(item["input"])
def accuracy(*, input, output, expected_output, metadata, **kwargs):
    return Evaluation(name="accuracy", value=float(expected_output.lower() in output.lower()))
def avg_acc(*, item_results, **kwargs):    # run-level evaluator
    ...
result = langfuse.run_experiment(name="Geo", run_name="r1", data=local_data, task=my_task,
    evaluators=[accuracy], run_evaluators=[avg_acc], max_concurrency=10, metadata={"model": "gpt-4"})
# hosted dataset:
langfuse.get_dataset("my-ds").run_experiment(name="Prod test", task=my_task)
```
— [Langfuse experiments via SDK](https://langfuse.com/docs/evaluation/experiments/experiments-via-sdk)
- Local data shape: `{"input": ..., "expected_output": ...}`. When the experiment runs against a hosted dataset, `run_name` becomes the dataset-run name. Python SDK v4 / JS v5 removed the older dataset-run helpers (e.g. `item.link()`). — [Langfuse experiments via SDK](https://langfuse.com/docs/evaluation/experiments/experiments-via-sdk)

### Inferences
- Patterns worth copying: (a) a keyword-only `task(*, item, **kwargs)` signature, which can be extended without breaking callers; (b) item-level vs run-level evaluators; (c) `source_trace_id` on dataset items for provenance; (d) `status=ARCHIVED` rather than delete; (e) time-travel versioning by timestamp. All of these map easily onto DuckDB tables.
- Interop target: ingest OTLP/HTTP JSON + protobuf at a Langfuse-compatible path, and read `gen_ai.*` + OpenInference + `langfuse.*` attributes. A customer could then point an existing exporter at our tester. Exporting dataset items as `{input, expected_output, metadata, source_trace_id}` JSONL would round-trip with Langfuse's create_dataset_item API.

### Gaps
- Exact REST endpoints for dataset items and annotation queues were not fetched (see the OpenAPI spec at langfuse.com).
- No hardware sizing figures. The current Langfuse server release number was not captured (docs say "v4"; OTel requires v3.22.0+).
- Whether Langfuse self-host phones home by default, and the opt-out variable: not confirmed this session.

## Arize Phoenix: OpenInference, phoenix.otel, datasets/experiments, self-hosting, license

### Takeaway
Phoenix is the lightest self-hosted option: one container, SQLite by default, optional Postgres. It is explicitly air-gappable through `PHOENIX_ALLOW_EXTERNAL_RESOURCES=false`. It is licensed **Elastic License 2.0**, which is free to self-host but is not OSI open source. Its experiment API binds task and evaluator arguments by parameter name.

### Cited Findings
- License: Elastic License 2.0 (ELv2). Deployment options: Docker Hub `arizephoenix/phoenix`, Docker Compose, a Helm chart, `pip install arize-phoenix` or `uvx arize-phoenix serve`, and one-click deploys to cloud platforms. Telemetry is on by default (basic web analytics only); disable it with `PHOENIX_TELEMETRY_ENABLED=false`. — [Phoenix GitHub](https://github.com/Arize-ai/phoenix)
- "Free to self-host with no feature limitations". Self-hosted auth covers OAuth2, LDAP, local accounts and RBAC. Data stays in your infrastructure and "can be fully air-gapped". Images come in root, nonroot and debug variants with pinned tags. — [Phoenix self-hosting](https://arize.com/docs/phoenix/self-hosting)
- Storage: SQLite by default, in a **temporary folder** unless you set `PHOENIX_WORKING_DIR` (default `~/.phoenix/`) or `PHOENIX_SQL_DATABASE_URL` (`postgresql://user:pw@host/db` or `sqlite:///path.db`). Postgres can also be configured with the `PHOENIX_POSTGRES_*` variables. — [Phoenix configuration](https://arize.com/docs/phoenix/self-hosting/configuration)
- Ports: 6006 HTTP (UI + OTLP protobuf at `/v1/traces`) and 4317 gRPC OTLP. Clients use `PHOENIX_COLLECTOR_ENDPOINT`, and `register()` defaults to gRPC for a bare URL. — [Phoenix configuration](https://arize.com/docs/phoenix/self-hosting/configuration)
- Air-gap knobs: `PHOENIX_ALLOW_EXTERNAL_RESOURCES=false` (since 11.15.0) stops Google Fonts, telemetry and the WASM sandbox download. `PHOENIX_DISABLE_MODEL_COST_AUTO_UPDATE=true` stops the daily fetch of model prices from GitHub. Auth: `PHOENIX_ENABLE_AUTH` (enabled automatically for a non-loopback host) and `PHOENIX_API_KEY` on clients. — [Phoenix configuration](https://arize.com/docs/phoenix/self-hosting/configuration)
- Instrumentation: built on OpenTelemetry. OpenInference provides auto-instrumentors (OpenAI, Anthropic, LangChain, LlamaIndex, Claude Agent SDK, ...). `arize-phoenix-otel` is "a lightweight wrapper around OpenTelemetry primitives with Phoenix-aware defaults". `npx @arizeai/phoenix-cli setup` auto-instruments an app. — [Phoenix GitHub](https://github.com/Arize-ai/phoenix)
- Snippet **[unverified this session]**: `from phoenix.otel import register; tracer_provider = register(project_name="my-app", auto_instrument=True)`.
- Datasets: "a versioned collection of examples". Each example has `input`, an optional reference `output`, and `metadata`. — [Phoenix datasets overview](https://arize.com/docs/phoenix/datasets-and-experiments/overview-datasets)
- Experiments: `from phoenix.client import Client; client.experiments.run_experiment(...)`. There is also an `AsyncClient` / `async_run_experiment`. The legacy import is `phoenix.experiments.run_experiment`. **Tasks are bound by parameter name.** A one-parameter task receives `input`. Otherwise a task can request any of `input`, `expected`, `reference` (alias for expected), `metadata` and `example`. Evaluators can additionally take `output` and `trace_id`. — [Phoenix client reference](https://arize-phoenix.readthedocs.io/projects/client/api/experiments.html); [phoenix-client docs index](https://github.com/Arize-ai/phoenix/blob/main/packages/phoenix-client/docs/source/index.md)
  ```python
  from phoenix.client.experiments import run_experiment
  dataset = client.datasets.get_dataset(dataset="my-dataset")
  def my_task(input, metadata, expected): ...
  def my_evaluator(output, input, expected, metadata): return score
  run_experiment(dataset=dataset, task=my_task, evaluators=[my_evaluator], experiment_name="x")
  ```
- Arize AX (commercial SaaS) has a different client, `client.experiments.run(name, dataset, task, evaluators, concurrency, dry_run, dry_run_count, exit_on_error)`. There the task receives `dataset_row`, and `dry_run=True` runs locally without logging. — [Arize AX run experiments](https://arize.com/docs/phoenix/datasets-and-experiments/how-to-experiments/run-experiments)

### Inferences
- ELv2 allows internal self-hosting and commercial use. It forbids offering the software to third parties as a hosted or managed service. A client running Phoenix in their own network is fine. Bundling Phoenix inside our product as a managed service would not be. Based on the standard ELv2 terms; the license text was not re-read this session.
- Pattern worth copying: name-based argument injection (`input/expected/metadata/example/output/trace_id`). It lets a customer write `def task(input)` with no SDK types, which suits a "point us at your function" tester.
- Phoenix's single container with SQLite is the closest infra analogue to our single-process FastAPI + DuckDB MVP.

### Gaps
- The exact Phoenix APIs for creating a dataset from spans (`client.datasets.create_dataset(dataframe=..., input_keys=..., output_keys=..., metadata_keys=...)`, span → dataset in the UI) were not verified this session.
- Latest Phoenix release number and date not captured.

## TruLens: wrappers, feedback functions, OTel mode, maintenance

### Takeaway
TruLens is MIT and actively maintained by Snowflake; the latest release is 2.17.0 (2026-12-04). It has moved to OTel-only: non-OTEL mode, Lens and Select are deprecated. Its integration model wraps an app object (`TruApp(app, main_method_name=...)`) rather than taking a plain dataset+task runner.

### Cited Findings
- 2.17.0 (Dec 4 2026) deprecates non-OTEL mode, Lens and Select. It adds conversation metrics (stance stability, role adherence) and a destructive-actions metric for coding-agent traces. — [Zenodo TruLens 2.17.0](https://zenodo.org/records/24837034)
- 2.16.0 (Oct 19 2026) removes Streamlit-in-Snowflake dashboard support and requires Python ≥3.10. — [Zenodo TruLens 2.16.0](https://zenodo.org/records/23480281); [PR #2952](https://github.com/truera/trulens/pull/2952)
- "Snowflake actively maintains TruLens in open source". MIT. — [trulens.org](https://www.trulens.org/)
- OTel has been on by default since trulens-core 1.5.0 (`TRULENS_OTEL_TRACING`). Snowflake's AI Observability usage: `TruApp(rag, app_name=..., app_version=..., connector=SnowflakeConnector(snowpark_session=session), main_method_name="query")`. — [Snowflake guide](https://www.snowflake.com/en/developers/guides/compare-and-evaluate-chunking-strategies/) (summarized via search; not fetched directly)

### Inferences
- TruLens works best for teams already on Snowflake. The "wrap the app object and name its main method" pattern is a useful alternative target shape for class-based apps (`main_method_name`).

### Gaps
- Default local storage (SQLite via `TruSession`) and the current feedback-function API (`Feedback(provider.relevance).on_input_output()`) were not verified this session.
- No TruLens "trace → dataset" curation feature was found.

## MLflow: mlflow.genai.evaluate, tracing, scorers, evaluation datasets, self-hosted server

### Takeaway
MLflow 3's `mlflow.genai.evaluate(data, predict_fn, scorers)` unpacks each row's `inputs` dict into keyword arguments for `predict_fn`. It can also score pre-computed outputs or traces with no predict_fn. Evaluation datasets are built with `create_dataset` + `merge_records`, which accepts traces from `search_traces`. That makes it a first-class trace→dataset path, fully self-hostable under Apache-2.0 with `mlflow server`.

### Cited Findings
- Evaluate shape: `mlflow.genai.evaluate(data=..., predict_fn=..., scorers=[...])`. Records look like `{"inputs": {...}, "expectations": {...}}`, optionally with outputs and traces. Built-in judges include `Correctness()` and `Guidelines(name=..., guidelines=...)`. A custom scorer is written with the `@scorer` decorator. `mlflow server --port 5000` starts the UI. — [MLflow eval & monitor](https://mlflow.org/docs/latest/genai/eval-monitor/)
- `predict_fn` must accept the keys of `inputs` as keyword arguments (`{"inputs": {"question": ...}}` → `predict_fn(question=...)`), and must emit exactly one MLflow trace per call. Without predict_fn, pass `inputs`/`outputs`/`expectations` columns directly. — [Databricks eval harness](https://docs.azure.cn/en-us/databricks/mlflow3/genai/eval-monitor/concepts/eval-harness); [mlflow.genai API](https://mlflow.org/docs/latest/python_api/mlflow.genai.html)
- Scorers can take `inputs`, `outputs`, `expectations` and `trace`, e.g. `@scorer def fast(inputs, outputs, trace): return trace.info.execution_duration < 1000`. — [Databricks scorers](https://docs.databricks.com/gcp/mlflow3/genai/eval-monitor/concepts/scorers)
- Datasets: `create_dataset(name=..., experiment_id=..., tags=...)`, then `dataset.merge_records([{"inputs":..., "expectations":...}])`. Traces from `mlflow.search_traces(..., return_type="list")` can be merged too, and expectations attached to those traces carry over. — [MLflow end-to-end workflow](https://mlflow.org/docs/latest/genai/datasets/end-to-end-workflow/). A Medium guide passes a DataFrame to `merge_records` instead, so there is possibly a version difference. — [Medium (secondary)](https://medium.com/@ankity09/the-complete-guide-to-mlflow-3-0-genai-evaluation-building-a-test-suite-for-your-ai-applications-954b53e1bddc)

### Inferences
- The `inputs`/`outputs`/`expectations` triple is a clean dataset schema to borrow. Splitting expectations into a dict (e.g. `expected_response`, `must_mention`, `guidelines`) is more flexible than a single `expected_output`.
- Evaluating stored traces without re-running the app ("offline scoring of production traffic") is a mode our tester should support alongside live re-execution.

### Gaps
- Fetching mlflow.org/docs/latest/genai/eval-monitor/running-evaluation/ returned 403. The current MLflow version (3.x) and its OTLP ingestion endpoint were not verified this session.
- Self-hosted server backends (SQL store + artifact store) were not detailed this session.

## Braintrust: Eval(), datasets, AI proxy/gateway, self-host/hybrid

### Takeaway
Braintrust's `Eval(project, data, task, scores)` is the canonical minimal eval shape. Self-hosting, however, is **hybrid only**: the data plane (API, Postgres, Redis, object storage, Brainstore) runs in your cloud, but the control plane and UI stay Braintrust-hosted. That makes it unsuitable for fully air-gapped networks.

### Cited Findings
- `Eval("My project", experiment_name=..., data=init_dataset(project=..., name=...), task=lambda input: call_model(input), scores=[Factuality], metadata={...})`. The TypeScript equivalent loads data with `initDataset`. Run with `npx braintrust run`; Python files are named `eval_*.py`. — [Braintrust autoevals](https://www.braintrust.dev/docs/evaluate/autoevals); [Run in code](https://docs.braintrust.dev/evaluate/run-in-code)
- `trial_count=3` runs each input several times to measure variance. — [Braintrust blog](https://www.braintrust.dev/blog/any-framework-any-provider)
- Proxy/gateway: OpenAI-compatible, at `baseURL: "https://api.braintrust.dev/v1/proxy"` with the Braintrust API key. Autoevals falls back from `OPENAI_BASE_URL` to `BRAINTRUST_AI_GATEWAY_URL`. — [autoevals GitHub](https://github.com/braintrustdata/autoevals)
- Hybrid model: the data plane (traces, datasets, experiments) is deployed with Terraform on AWS, GCP or Azure, and you can self-host the Braintrust Gateway there. The control plane (UI, auth, metadata) is Braintrust-hosted and "does not store or process your sensitive data". The two planes communicate for auth and metadata sync. Telemetry goes to Braintrust by default. New organizations are directed to "Bring your own cloud". — [Braintrust self-hosting](https://docs.braintrust.dev/guides/self-hosting)

### Inferences
- Patterns worth copying: `trial_count` for repeated runs (directly relevant to noise-aware reliability testing), and an OpenAI-compatible proxy as a zero-code way to capture traffic.
- Not feasible for no-SaaS networks, because the control plane is always remote.

### Gaps
- Pricing tier for hybrid self-hosting, and whether a fully on-prem option exists, were not stated on the fetched page.

## LangSmith: evaluate(target, data, evaluators), datasets from runs, self-hosting

### Takeaway
`evaluate(target, data=..., evaluators=[...])` uses `target(inputs: dict) -> dict` and `evaluator(inputs, outputs, reference_outputs)`. Self-hosting requires an Enterprise license on Kubernetes. Air-gapped installs are possible only with an offline license (Helm chart ≥0.17.0).

### Cited Findings
- `ls_client.evaluate(target, data=dataset.name, evaluators=[correct], experiment_prefix=..., description=..., max_concurrency=4, metadata=...)`. The target is `@traceable def target(inputs: dict) -> dict`. The evaluator is `def correct(inputs: dict, outputs: dict, reference_outputs: dict) -> bool`. Datasets: `create_dataset(dataset_name=...)` and `create_examples(dataset_id=..., examples=[{"inputs":{...},"outputs":{...}}])`. Requires `langsmith>=0.3.13` (Python). — [LangSmith evaluate](https://docs.langchain.com/langsmith/evaluate-llm-application)
- The docs page is inconsistent: the target returns a dict in one example and a str in another. — [LangSmith evaluate](https://docs.langchain.com/langsmith/evaluate-llm-application)
- Self-hosted is an Enterprise add-on that needs a license key. It runs on Kubernetes (tested on GKE, EKS, AKS, OpenShift ≥4.14) via Helm or Terraform. Recommended externals: Postgres, Redis, ClickHouse and blob storage. Without offline mode it needs outbound access to `beacon.langchain.com` for license checks and usage reporting. Air-gapped mode needs an offline license and Helm chart ≥0.17.0, and some features are beta or gated there. — [LangSmith Kubernetes](https://docs.langchain.com/langsmith/kubernetes); [Self-hosted overview](https://docs.langchain.com/langsmith/deploy-to-self-hosted-overview)
- The backend and UI are closed source; the SDKs are open source. — [Langfuse compare page (competitor source)](https://langfuse.com/compare/langsmith)

### Inferences
- The `inputs/outputs/reference_outputs` naming is widely recognized. Accepting both LangSmith-style (`inputs`, `outputs`) and Langfuse-style (`input`, `expected_output`) field names on import would make migration cheap.

### Gaps
- "Add run to dataset" and annotation-queue APIs were not fetched this session (the page linked out). From memory **[unverified this session]**: `client.create_example(inputs=run.inputs, outputs=run.outputs, dataset_id=..., source_run_id=run.id)` and annotation queues in the UI.

## Opik (Comet), Helicone, Laminar, W&B Weave: integration shape and self-hosting

### Takeaway
Opik is Apache-2.0 with a full-featured Docker Compose self-host, but it is heavy (MySQL, Redis, ClickHouse, ZooKeeper, MinIO). Helicone is an Apache-2.0 proxy, possibly in maintenance mode. Laminar's core is Apache-2.0, with ELv2 enterprise images for some features. W&B Weave can only be self-hosted inside licensed W&B Self-Managed on Kubernetes.

### Cited Findings
- Opik: Apache-2.0. Run `./opik.sh` or `docker compose --profile opik up -d`. The stack starts MySQL, Redis, ClickHouse, ZooKeeper, MinIO and 3 app containers, with the UI on :5173. Helm is also available. — [Opik GitHub](https://github.com/comet-ml/opik); [Opik local deployment](https://www.comet.com/docs/opik/self-host/local_deployment)
- Helicone: Apache-2.0, proxy-based ("one line of code" by changing the base URL). Docker Compose for self-host; an Enterprise Helm chart is available on request. — [Helicone GitHub](https://github.com/Helicone/helicone). A claim of a Mintlify acquisition (Mar 2026) and maintenance mode comes from a single review site and is **unconfirmed**. — [llmtools.cc](https://llmtools.cc/tool/helicone/)
- Laminar: Apache-2.0 core, self-hosted via `docker compose up -d`, with Helm also available. Signals, clusters and alerts ship as ELv2 enterprise images that need a key. — [lmnr PyPI](https://pypi.org/project/lmnr/); [Laminar article](https://laminar.sh/article/arize-phoenix-alternatives-2026)
- W&B Weave: self-host only through W&B Self-Managed, which needs a valid W&B Server license ("cannot start" without one). Deployment uses the Kubernetes Operator + Helm, plus ClickHouse (Altinity operator), MySQL, Redis and S3. There is no Docker Compose option. — [Weave self-managed](https://docs.wandb.ai/weave/guides/platform/weave-self-managed); [W&B self-managed requirements](https://docs.coreweave.com/products/wandb/platform/hosting/self-managed/requirements)

### Inferences
- Opik's `evaluate(dataset, task, scoring_metrics)` and Weave's `Evaluation(dataset, scorers).evaluate(model)` follow the same data/task/scorers triad (from memory **[unverified this session]**).

### Gaps
- Opik/Weave evaluate signatures and their trace→dataset features were not fetched this session.

## Cross-platform: target function signatures and trace -> dataset -> regression-test curation

### Takeaway
Every platform has converged on **dataset × task × scorers → experiment run**. They differ on two things: how the task receives the item, and whether dataset items keep a link back to their source trace.

### Cited Findings
| Platform | Task signature | Evaluator signature | Item schema | Trace→dataset |
|---|---|---|---|---|
| Langfuse | `task(*, item, **kw)` | `(*, input, output, expected_output, metadata, **kw)` → `Evaluation`; plus run-level `(*, item_results)` | input, expected_output, metadata, source_trace_id, source_observation_id, status | UI "Add to → Dataset", batch with JSON-path mapping, annotation queues — [Langfuse](https://langfuse.com/docs/evaluation/experiments/datasets) |
| Phoenix | named binding: `input`, `expected`/`reference`, `metadata`, `example` | adds `output`, `trace_id` | input, output, metadata (versioned) | spans→dataset (gap) — [Phoenix client](https://arize-phoenix.readthedocs.io/projects/client/api/experiments.html) |
| MLflow | `predict_fn(**inputs)`, one trace per call | `@scorer (inputs, outputs, expectations, trace)` | inputs, outputs, expectations, trace | `search_traces` → `merge_records` — [MLflow](https://mlflow.org/docs/latest/genai/datasets/end-to-end-workflow/) |
| LangSmith | `target(inputs: dict) -> dict` | `(inputs, outputs, reference_outputs)` | inputs, outputs | (gap) — [LangSmith](https://docs.langchain.com/langsmith/evaluate-llm-application) |
| Braintrust | `task(input)` | autoevals scorers | input, expected, metadata | (gap) — [Braintrust](https://www.braintrust.dev/docs/evaluate/autoevals) |
| TruLens | wraps the app object, `main_method_name` | feedback functions | n/a | n/a — [trulens.org](https://www.trulens.org/) |

### Inferences
- Recommended MVP target contract:
  - Accept a Python callable `task(input, *, metadata=None, expected=None)` with Phoenix-style named binding, or an HTTP endpoint target (POST JSON).
  - Item schema `{id, input, expected_output|expectations, metadata, source_trace_id, status, version_ts}`.
  - Run-level evaluators to compute reliability statistics across `trial_count` repetitions.
- Curation workflow to implement:
  1. Ingest OTLP traces.
  2. Filter (errors, low score, user feedback).
  3. Annotation queue with score configs plus "corrected output".
  4. "Add to dataset", keeping `source_trace_id` and using the corrected output as the expected output.
  5. Store versioned, archive-not-delete items.
  6. Run the regression experiment against a pinned dataset version.
- Import/export priorities:
  - Langfuse: OTLP in; dataset JSONL/CSV out with matching field names.
  - Phoenix: OTLP + OpenInference attributes.
  - MLflow: `inputs`/`expectations` records.
  - LangSmith: `inputs`/`outputs` examples.

### Gaps
- Dataset export file formats (JSONL vs CSV specifics) for each platform were not verified.

## Air-gapped / no-SaaS feasibility and infra footprint

### Takeaway
Fully feasible in an air-gapped network: Phoenix (lightest), Langfuse, Opik, Laminar core, MLflow and TruLens. LangSmith needs an Enterprise offline license and Weave needs a W&B Server license; both run on Kubernetes. Braintrust is not feasible because its control plane is always SaaS.

### Cited Findings
- Phoenix: 1 container + SQLite or Postgres, ELv2, "can be fully air-gapped", with `PHOENIX_ALLOW_EXTERNAL_RESOURCES=false`. — [Phoenix self-hosting](https://arize.com/docs/phoenix/self-hosting); [config](https://arize.com/docs/phoenix/self-hosting/configuration)
- Langfuse: web + worker + Postgres + ClickHouse + Redis + S3. MIT core. "Internet access is optional". — [Langfuse self-hosting](https://langfuse.com/self-hosting)
- Opik: about 8 containers (MySQL, Redis, ClickHouse, ZooKeeper, MinIO + 3 app containers), Apache-2.0. — [Opik GitHub](https://github.com/comet-ml/opik)
- LangSmith: Kubernetes plus Postgres, Redis, ClickHouse and blob storage. Needs an Enterprise license and an offline license for air-gap. — [LangSmith Kubernetes](https://docs.langchain.com/langsmith/kubernetes)
- Weave: Kubernetes operator plus ClickHouse, MySQL, Redis and S3, with a W&B Server license. — [Weave self-managed](https://docs.wandb.ai/weave/guides/platform/weave-self-managed)
- Braintrust: hybrid only, with the control plane hosted by Braintrust. — [Braintrust self-hosting](https://docs.braintrust.dev/guides/self-hosting)

### Inferences
- **Licensing flags for commercial self-hosting:**
  - Phoenix (ELv2) and Laminar enterprise images (ELv2) cannot be resold as a managed service.
  - Langfuse `ee/` features need a key.
  - LangSmith and Weave are proprietary and licensed.
  - MIT/Apache options: Langfuse core, Opik, Helicone, Laminar core, MLflow, TruLens.
- A single-process FastAPI + DuckDB tester would be lighter than every option here except Phoenix-on-SQLite. That is a real differentiator for locked-down customers. The ClickHouse-based stacks (Langfuse, Opik, LangSmith, Weave) all need at least 4 stateful services.

### Gaps
- No vendor-published minimum CPU/RAM figures were captured for any platform.
