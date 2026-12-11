# Tracing / observability standards for LLM applications (OTel GenAI, OpenInference, instrumentors, OTLP ingest)

Research date: 2026-12-11. All "current" claims are as of that date. Sources fetched directly where possible; secondary blog sources are flagged as such.

## 1. OpenTelemetry GenAI semantic conventions: version, stability, spans, attributes, content capture, agents, metrics, evaluation

### Takeaway
The GenAI conventions left the main semconv repo in v1.42.0 (June 2026). They now live in `open-telemetry/semantic-conventions-genai`, whose first release is v0.1.0 (21 Nov 2026, built on semconv v1.45.0). Every `gen_ai.*` span, attribute, event and metric is still at **Development** status, nothing is stable, and v0.1.0 brought many breaking renames. The core inference contract is stable enough to map against: span name `{gen_ai.operation.name} {gen_ai.request.model}`, kind CLIENT, the required attributes `gen_ai.operation.name` and `gen_ai.provider.name`, `gen_ai.usage.input_tokens/output_tokens`, and opt-in structured `gen_ai.input.messages`/`gen_ai.output.messages`. A `gen_ai.evaluation.result` event exists, and it is the natural hook for a testing tool.

### Cited Findings

**Where the conventions live, versions and stability**
- semconv v1.42.0 (12 Jun 2026) deprecated all `gen_ai.*` attributes, metrics, events and spans in the main repo and moved them: "Move Generative AI semantic conventions to a dedicated repository." The last in-repo GenAI changes shipped in v1.41.0 (28 Apr 2026). Later main releases: v1.43.0 (3 Jul), v1.44.0 (4 Aug), v1.45.0 (2 Nov) — [semantic-conventions releases](https://github.com/open-telemetry/semantic-conventions/releases)
- The new repo is `open-telemetry/semantic-conventions-genai`. It covers "spans, metrics, and events for GenAI clients", plus MCP and provider-specific conventions such as OpenAI. Docs are generated from YAML in `model/`, and the README's Schema URL section reads "TODO" — [semantic-conventions-genai repo](https://github.com/open-telemetry/semantic-conventions-genai)
- The first standalone release is **v0.1.0** (21 Nov 2026): "First standalone release of the GenAI semantic conventions". It lists changes since semconv v1.41.0 and depends on semconv v1.45.0 — [semantic-conventions-genai releases](https://github.com/open-telemetry/semantic-conventions-genai/releases)
- Stability: the inference doc is "Status: Development". All `gen_ai.*` attributes are Development, and only `error.type`, `server.address` and `server.port` are Stable — [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md). A secondary summary agrees: "Every GenAI span attribute and metric in the spec still carries Development status" — [Datadog OTel news May 2026](https://opensource.datadoghq.com/otel-news/2026/05/), [particula.tech "0 of 63 Are Stable"](https://particula.tech/blog/opentelemetry-genai-semantic-conventions-stable)

**Rename history that matters for ingest (an ingester must accept old and new keys)**
- v1.37.0 (25 Aug 2025) renamed `gen_ai.system` to `gen_ai.provider.name`. It added `gen_ai.system_instructions`, `gen_ai.input.messages` and `gen_ai.output.messages` to replace the per-message events, which it deprecated (`gen_ai.user.message`, `gen_ai.choice`, etc.). It also dropped the `gen_ai.` prefix from `gen_ai.openai.*` — [semconv releases](https://github.com/open-telemetry/semantic-conventions/releases)
- v1.38.0 (Oct 2025) added the **evaluation event**, `gen_ai.tool.definitions` on `invoke_agent`, `gen_ai.tool.call.arguments`/`gen_ai.tool.call.result` on `execute_tool`, and reasoning message parts — [semconv releases](https://github.com/open-telemetry/semantic-conventions/releases)
- v1.40.0 (Feb 2026) added retrieval spans, `gen_ai.agent.version` and cache-token attributes. v1.41.0 (Apr 2026) split `invoke_agent` into client and internal spans. It also added `gen_ai.usage.reasoning.output_tokens`, `gen_ai.request.stream`, `gen_ai.response.time_to_first_chunk`, the metrics `gen_ai.client.operation.time_to_first_chunk`/`time_per_output_chunk`, and a `gen_ai.client.operation.exception` event — [semconv releases](https://github.com/open-telemetry/semantic-conventions/releases)
- Breaking changes in genai v0.1.0:
  - Semconv group ids: `gen_ai.inference.client` became `gen_ai.client.inference`, `gen_ai.embeddings.client` became `gen_ai.client.embeddings`, `gen_ai.invoke_agent.client` became `gen_ai.client.invoke_agent`, and `gen_ai.execute_tool.internal` became `gen_ai.execute_tool`.
  - `invoke_workflow` merged into `gen_ai.invoke_agent.internal`, and `gen_ai.workflow.name` became `gen_ai.agent.name`.
  - `gen_ai.usage.cache_creation.input_tokens` became `gen_ai.usage.cache_write.input_tokens`.
  - Provider value `mistral_ai` became `mistral`.
  - `gen_ai.request.top_k` changed from double to int.
  - Message attributes must now be structured values (the JSON-string fallback is removed for spans).
  - `gen_ai.output.messages[].finish_reason` is deprecated in favour of `gen_ai.response.finish_reasons`.
  - Added: A2A, memory and `plan` operations, and `gen_ai.conversation.compacted`.
  - Sources: [genai releases](https://github.com/open-telemetry/semantic-conventions-genai/releases), [genai CHANGELOG](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/CHANGELOG.md)
  - Note: names like `gen_ai.client.inference` are semconv group or definition ids. The runtime span **name** is still `{operation} {model}` (see below).

**Inference span (chat / text_completion / generate_content)**
- Span name: "SHOULD be the first of the following for which all attributes are available": `{gen_ai.operation.name} {gen_ai.request.model}` (e.g. `chat gpt-4o`), else `{gen_ai.operation.name}`. "Span kind SHOULD be `CLIENT`" — [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md)
- Requirement levels (same source):
  - **Required:** `gen_ai.operation.name`, `gen_ai.provider.name`
  - **Conditionally Required:** `error.type`, `gen_ai.conversation.id`, `gen_ai.output.type`, `gen_ai.prompt.name`, `gen_ai.prompt.version`, `gen_ai.request.choice.count`, `gen_ai.request.model`, `gen_ai.request.seed`, `gen_ai.request.service_tier`, `gen_ai.request.stream`, `gen_ai.request.top_k`, `gen_ai.response.service_tier`, `server.port`
  - **Recommended:** `gen_ai.request.temperature`, `gen_ai.request.top_p`, `gen_ai.request.max_tokens`, `gen_ai.request.frequency_penalty`, `gen_ai.request.presence_penalty`, `gen_ai.request.stop_sequences`, `gen_ai.request.reasoning.level`, `gen_ai.request.previous_response.id`, `gen_ai.response.id`, `gen_ai.response.model`, `gen_ai.response.finish_reasons`, `gen_ai.response.time_to_first_chunk`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, the usage breakdowns (cache_read, cache_write, reasoning, audio, image, text), `gen_ai.conversation.compacted`, `server.address`
  - **Opt-In:** `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions`, `gen_ai.tool.definitions`, `gen_ai.prompt.variables`, and the `_ref` variants of each (`gen_ai.input.messages_ref`, etc.). The `_ref` variants hold a URI to external storage instead of inline content.
- Well-known `gen_ai.operation.name` values: `chat`, `create_agent`, `create_memory`, `create_memory_store`, `delete_memory`, `delete_memory_store`, `embeddings`, `execute_tool`, `fetch_response`, `generate_content`, `invoke_agent`, `invoke_runner`, `invoke_workflow`, `plan`, `realtime_inference`, `retrieval`, `search_memory`, `text_completion`, `update_memory`, `upsert_memory`, `user_speech` — [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md)
- Well-known `gen_ai.provider.name` values: `anthropic`, `aws.bedrock`, `azure.ai.inference`, `azure.ai.openai`, `cohere`, `deepseek`, `gcp.gemini`, `gcp.gen_ai`, `gcp.vertex_ai`, `groq`, `ibm.watsonx.ai`, `mistral`, `moonshot_ai`, `ollama`, `openai`, `perplexity`, `x_ai`. There is no well-known value for vLLM or self-hosted OpenAI-compatible servers; treat the provider as free text — [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md)

**Message content structure**
- `gen_ai.input.messages` and `gen_ai.output.messages` hold an array of `{role, parts: [...]}`:
  - Roles include `user`, `assistant` and `tool`.
  - Part types include `text` (`content`), `tool_call` (`id`, `name`, `arguments`) and `tool_call_response` (`id`, `response`).
  - Input messages "MUST be provided in the order they were sent to the model". Each output message is one choice or candidate.
  - `gen_ai.system_instructions` is used when the provider accepts system instructions separately from the chat history.
  - `gen_ai.response.finish_reasons` is a string array, e.g. `["stop"]`.
  - Source: [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md)
- `gen_ai.response.time_to_first_chunk` is a double in seconds. It is measured from the start of the logical operation, including retries — [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md)
- v0.1.0 requires structured (AnyValue) values for these attributes on spans and removes the JSON-string fallback. In practice, the deprecated openai-v2 2.4b0 in latest-experimental mode still emits them "as JSON strings" — [genai releases](https://github.com/open-telemetry/semantic-conventions-genai/releases), [Laminar article, 26 Nov 2026](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)

**Content capture (opt-in)**
- Spec text: instrumentations "SHOULD NOT capture them by default, but SHOULD provide an option for users to opt in". The env var is `OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT`, with values `NO_CONTENT` (default), `SPAN_ONLY`, `EVENT_ONLY` and `SPAN_AND_EVENT`. External storage plus a `_ref` on the span is "recommended in production environments where telemetry volume is a concern" — [gen-ai-spans.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/gen-ai-spans.md), [genai CHANGELOG](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/CHANGELOG.md)
- Conflict between spec and implementation: the shipping Python instrumentation uses a *different* env var, `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT`, with lowercase values `span_only|event_only|span_and_event|no_content` — [PyPI opentelemetry-instrumentation-genai-openai](https://pypi.org/project/opentelemetry-instrumentation-genai-openai/); the Laminar test also notes the mismatch — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)

**Agent and tool spans**
- `invoke_agent` comes in a client span (`gen_ai.client.invoke_agent`, for remote agents) and an internal span (`gen_ai.invoke_agent.internal`, for in-process agents and workflows). `gen_ai.agent.name` is sampling-relevant.
- `execute_tool` carries `gen_ai.tool.name` (required for span naming), `gen_ai.tool.call.arguments` and `gen_ai.tool.call.result`.
- `invoke_agent` can carry `gen_ai.tool.definitions`.
- Sources: [semconv releases v1.38–v1.41](https://github.com/open-telemetry/semantic-conventions/releases), [genai releases](https://github.com/open-telemetry/semantic-conventions-genai/releases)
- Observed in practice: `gen_ai.operation.name=execute_tool` for tools and `invoke_agent` for agents — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)

**Metrics**
- Older name (≤ v1.41, still emitted by many libraries): `gen_ai.client.token.usage` (histogram with `gen_ai.token.type` = input/output) and `gen_ai.client.operation.duration`.
- In genai v0.1.0, `gen_ai.client.token.usage` is replaced for inference by `gen_ai.client.inference.operation.input_tokens` and `gen_ai.client.inference.operation.output_tokens`, and for embeddings by `gen_ai.client.embeddings.operation.input_tokens`. New per-operation duration metrics cover inference, embeddings, invoke_agent (`gen_ai.invoke_agent.duration`) and execute_tool, and those operations "moved off `gen_ai.client.operation.duration`" — [genai CHANGELOG](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/CHANGELOG.md), [genai releases](https://github.com/open-telemetry/semantic-conventions-genai/releases)
- Streaming metrics added in v1.41: `gen_ai.client.operation.time_to_first_chunk` and `gen_ai.client.operation.time_per_output_chunk` — [semconv releases](https://github.com/open-telemetry/semantic-conventions/releases)

**Events**
- `gen_ai.evaluation.result` (Development, Recommended). "The event name MUST be `gen_ai.evaluation.result`." Attributes:
  - `gen_ai.evaluation.name` (Required, the metric name)
  - `gen_ai.evaluation.score.value` (double, Cond. Required)
  - `gen_ai.evaluation.score.label` (Cond. Required)
  - `gen_ai.evaluation.explanation` (Recommended)
  - `gen_ai.response.id` (Recommended)
  - `error.type` (Cond. Required)
  - Parenting: it "SHOULD be parented to GenAI operation span being evaluated when possible or set `gen_ai.response.id` when span id is not available."
  - Source: [gen-ai-events.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/gen-ai-events.md)
- `gen_ai.client.inference.exception` (Development) carries `exception.type`, `exception.message` and `exception.stacktrace`, with severity WARN (13), and is correlated with the inference span — [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md)

### Inferences
- An ingester must be **multi-version tolerant**:
  - provider: `gen_ai.provider.name` OR `gen_ai.system`
  - tokens: `gen_ai.usage.input_tokens` OR `gen_ai.usage.prompt_tokens`, and `gen_ai.usage.output_tokens` OR `gen_ai.usage.completion_tokens`
  - content: `gen_ai.input.messages` as structured value OR JSON string, OR the legacy `gen_ai.prompt`/`gen_ai.completion` and `gen_ai.prompt.N.content` (OpenLLMetry), OR log events (`gen_ai.user.message`, `gen_ai.choice`).
- For the tester's *emitted* spans, target genai v0.1.0 shapes but only use the subset that has not churned since v1.37: the span name, `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, the `gen_ai.usage.*` input/output tokens, `gen_ai.response.finish_reasons` and the evaluation event. Pin and record the schema version string.
- The `gen_ai.evaluation.result` event is exactly what a reliability tester produces (metric name, score, label, explanation). Emitting it parented to the tester's own `chat` span makes its results native in any OTel backend.

### Gaps
- I did not fetch the exact metric units and bucket boundaries for the v0.1.0 inference token and duration histograms. The changelog gives the names only.
- I could not find a published schema URL for genai v0.1.0 (the README says "TODO").
- I did not find a definition in the v0.1.0 docs for `gen_ai.client.inference.operation.details` (an event that carries content when `EVENT_ONLY` is used). Its exact name and attributes are unconfirmed.
- I found no timeline for when GenAI conventions might reach Stable.

## 2. OpenInference spec: span kinds, attribute keys, relationship to OTel GenAI

### Takeaway
OpenInference (Arize) is a parallel OTel-based vocabulary. It uses `openinference.span.kind` (12 kinds), generic `input.value`/`output.value`, `llm.model_name`, `llm.token_count.*`, and flattened, indexed lists (`llm.input_messages.0.message.role`). It is converging with GenAI semconv: an opt-in dual-write (`OPENINFERENCE_ENABLE_GENAI_SEMCONV=true`) exists, Phoenix converts `gen_ai.*` to OpenInference at ingest, and Arize has proposed donating the instrumentation code (not the spec) to OTel. The vocabularies still differ, so an ingester should map both.

### Cited Findings
- **Span kinds** (`openinference.span.kind`): `LLM`, `CHAIN`, `TOOL`, `RETRIEVER`, `RERANKER`, `EMBEDDING`, `AGENT`, `GUARDRAIL`, `EVALUATOR`, `PROMPT`, `DECISION`, `UNKNOWN` — [OpenInference semantic conventions](https://openinf.dev/spec/attributes/semantic-conventions.html)
- **Attributes** — [OpenInference semantic conventions](https://openinf.dev/spec/attributes/semantic-conventions.html):
  - I/O: `input.value`, `input.mime_type`, `output.value`, `output.mime_type`
  - LLM: `llm.model_name`, `llm.provider`, `llm.system`, `llm.invocation_parameters` (JSON string)
  - Messages: `llm.input_messages.{i}.message.role` / `.message.content`, `llm.output_messages.{i}.message.*`, and `message.tool_calls`. `llm.function_call` and `message.function_call_*` are deprecated.
  - Tokens: `llm.token_count.prompt`, `llm.token_count.completion`, `llm.token_count.total`, `llm.token_count.prompt_details.*`, `llm.token_count.completion_details.*`
  - Prompt templates: `llm.prompt_template.template`, `.variables`, `.version`
  - Retrieval: `retrieval.documents.{i}.document.content`, `.score`, `.id`
  - Context: `session.id`, `user.id`, `metadata`, `tag.tags`
  - Tool: `tool.name`, `tool.description`, `tool.id`, `tool.json_schema`, `tool.parameters`
  - Embedding: `embedding.embeddings`, `embedding.model_name`, `embedding.text`, `embedding.vector`, `embedding.invocation_parameters`
  - Reranker: `reranker.input_documents`, `reranker.output_documents`, `reranker.model_name`, `reranker.query`, `reranker.top_k`
- **Flattening:** "List of objects" attributes are flattened with zero-based indices (e.g. `llm.input_messages.0.message.role`). The page gives no spec version number, and most attributes are marked "Development" — [OpenInference semantic conventions](https://openinf.dev/spec/attributes/semantic-conventions.html)
- **Dual-write to GenAI:** JS `@arizeai/openinference-core` PR #4385 was merged 20 Nov 2026. With `OPENINFERENCE_ENABLE_GENAI_SEMCONV=true` (or `enableGenAISemconv`; default false) it "derives gen_ai.* attributes at span end from the already-masked OpenInference attributes". Existing `gen_ai.*` attributes are never overwritten, and provider finish reasons are mapped. It mirrors the Python reference `_genai_conversion.py`. `@arizeai/openinference-vercel` is not covered yet — [PR #4385](https://github.com/Arize-ai/openinference/pull/4385)
- Python OpenInference 0.1.77 supports the same env var — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)
- **Donation:** Arize submitted a proposal to donate the OpenInference *instrumentation code* to OTel. The OpenInference spec and conventions are out of scope, and OTel GenAI semconv remains the canonical vocabulary. The Collector gained `processor/gen_ai_normalizer` (#46069), which normalizes OpenInference and OpenLLMetry attributes to OTel GenAI — [Datadog OTel news May 2026](https://opensource.datadoghq.com/otel-news/2026/05/) (secondary)
- OTel GenAI now covers most OpenInference kinds. Reranker, guardrail, evaluator and decision remain OpenInference-only — [search summary of sentryml/eunomia analyses](https://sentryml.com/posts/openinference-vs-opentelemetry-genai-conventions/) (secondary; not independently verified)

### Inferences
- OpenInference's `input.value`/`output.value` are the easiest source of "prompt" and "actual answer" because they exist on every span kind. They may be JSON blobs (check `input.mime_type` = `application/json` vs `text/plain`).
- The `EVALUATOR` kind and GenAI's `gen_ai.evaluation.result` are the two vocabularies for a tester's results. Emit the GenAI event, and optionally also an OpenInference `EVALUATOR` span if Phoenix users are a target.

### Gaps
- I did not retrieve the full Python `_genai_conversion.py` mapping table or `spec/configuration/genai-semconv.md`.
- No OpenInference spec version number is published on the page.

## 3. Instrumentation libraries (official OTel, OpenLLMetry, OpenInference, frameworks, vLLM)

### Takeaway
There are three families, all on OTLP. Official OTel contrib instrumentations emit pure `gen_ai.*`. The OpenAI one has been renamed and continued as `opentelemetry-instrumentation-genai-openai` (1.3b0, pre-release), which always emits latest-experimental conventions. OpenLLMetry (Traceloop) uses `gen_ai.*` for model calls plus `traceloop.*` for workflows, agents and tools. OpenInference instrumentors emit OpenInference, with optional GenAI dual-write. vLLM emits one `llm_request` span per request, with older `gen_ai.usage.prompt_tokens`-style keys and custom `gen_ai.latency.*`.

### Cited Findings
- **Official OpenAI instrumentor:**
  - `opentelemetry-instrumentation-genai-openai` "continues the project previously published as opentelemetry-instrumentation-openai-v2". The latest is 1.3b0 (23 Oct 2026, pre-release, "not be stable for production use").
  - It covers chat completions, the Responses API and embeddings, with duration, token-usage and streaming TTFC metrics.
  - It follows the latest experimental GenAI semconv "unconditionally" (no env var).
  - Content is off by default and enabled via `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT`. There is an optional upload hook via `opentelemetry-util-genai[upload]`.
  - Source: [PyPI](https://pypi.org/project/opentelemetry-instrumentation-genai-openai/)
- The old `opentelemetry-instrumentation-openai-v2` 2.4b0 "defaults to v1.30 conventions without content capture". You need `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` for new message attributes (emitted as JSON strings). Its legacy content path uses log events — [Laminar, 26 Nov 2026](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)
- Secondary sources call the old package "deprecated (security patches only)". The PyPI page for the successor does not say so explicitly — [search summary](https://dev.to/azena-ai/opentelemetrys-genai-semantic-conventions-are-not-stable-yet-heres-what-actually-shipped-in-2026-3mke) vs [PyPI](https://pypi.org/project/opentelemetry-instrumentation-genai-openai/) (conflict, unresolved)
- Phoenix's release note mentions OTel-native contrib packages for **OpenAI, Anthropic and Google GenAI** — [Phoenix release note 05.15.2026](https://arize.com/docs/phoenix/release-notes/05-2026/05-15-2026-otel-semconv-conversion)
- **OpenLLMetry (Traceloop) 0.63.1:** model calls emit GenAI message attributes. SDK decorators keep `traceloop.span.kind` (e.g. `agent`, `tool`) and `traceloop.entity.input`/`traceloop.entity.output` — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)
- In July 2026, OpenLLMetry still emitted some deprecated `gen_ai.prompt`/`gen_ai.completion`. Traceloop's community package is confusingly named `opentelemetry-instrumentation-openai` (no `-v2`) — [search summary of dev.to/john-hodge posts](https://john-hodge.com/blog/opentelemetry-genai-semantic-conventions/) (secondary)
- **OpenInference instrumentors** (e.g. `openinference-instrumentation-openai`, `-langchain`, `-llama-index`) emit `openinference.span.kind`, `llm.model_name`, `llm.token_count.prompt` and indexed `llm.input_messages.{i}.message.*`. Python 0.1.77 is the version tested — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)
- **vLLM:**
  - Tracing is enabled with `--otlp-traces-endpoint=<url>` (e.g. `http://otel-collector:4317`). `--collect-detailed-traces` only adds model forward/execute timing. The OTel packages must be installed separately.
  - It emits one `llm_request` span per finished request and no span events. W3C context propagation attaches it to the caller's trace.
  - Attributes: `gen_ai.usage.prompt_tokens`, `gen_ai.usage.completion_tokens`, `gen_ai.request.max_tokens`/`top_p`/`temperature`, `gen_ai.response.model`, `gen_ai.request.id`, `gen_ai.request.n`, and custom `gen_ai.latency.time_in_queue`, `gen_ai.latency.time_to_first_token`, `gen_ai.latency.e2e`, `gen_ai.latency.time_in_model_prefill`/`decode`/etc.
  - Sources: [vLLM tracing API docs](https://docs.vllm.ai/en/stable/api/vllm/tracing/), [vllm/tracing/utils.py](https://github.com/vllm-project/vllm/blob/main/vllm/tracing/utils.py), [Dash0 blog](https://www.dash0.com/blog/observing-vllm-with-opentelemetry-and-dash0)
  - This comes from a search summary of those pages; I did not fetch the source file directly.

### Inferences
- vLLM spans carry no prompt or response content, only timings and tokens. They are useful for latency and throughput enrichment, not for building test cases.
- LangChain and LlamaIndex auto-instrumentation is in practice provided by OpenInference and OpenLLMetry, not by official OTel contrib. Ingest therefore needs both vocabularies.

### Gaps
- I did not verify official OTel contrib LangChain/LlamaIndex instrumentors or their status.
- I did not confirm exact OpenLLMetry package versions as of Dec 2026.

## 4. OTLP ingestion: minimal receiver, Collector file exporter, how Langfuse/Phoenix ingest

### Takeaway
A minimal OTLP/HTTP trace receiver is a single `POST /v1/traces` endpoint. It decodes `ExportTraceServiceRequest` as either binary protobuf (`application/x-protobuf`) or JSON (`application/json`), handles optional gzip, and returns 200. JSON can be parsed with the stdlib, but most SDK exporters default to protobuf, so a real receiver needs `opentelemetry-proto` + `protobuf`. Langfuse (`/api/public/otel/v1/traces`, HTTP JSON+protobuf, no gRPC) and Phoenix (`:6006/v1/traces`, gRPC `:4317`) both ingest OTLP and map GenAI plus OpenInference keys onto their own fields.

### Cited Findings
- **OTLP/HTTP:**
  - Default port 4318 and default traces path `/v1/traces`, with the body an `ExportTraceServiceRequest`.
  - Binary protobuf uses `Content-Type: application/x-protobuf`, and JSON uses `Content-Type: application/json`. The server should accept both on the same port.
  - JSON quirks: `traceId`/`spanId` are hex strings, 64-bit ints (including timestamps) are decimal strings (decoders accept numbers or strings), keys are lowerCamelCase, enums are integers, and receivers must ignore unknown fields.
  - gzip (`Content-Encoding: gzip`) must be supported by servers.
  - Default max request 64 MiB (413 if exceeded).
  - Success is 200 with an empty `partial_success`. Retryable codes are 429/502/503/504, and 400 is non-retryable.
  - OTLP is Stable for traces, metrics and logs.
  - Source: [OTLP spec](https://opentelemetry.io/docs/specs/otlp/)
- **Langfuse:**
  - Endpoint `/api/public/otel` (traces at `/api/public/otel/v1/traces`); self-hosted `http://localhost:3000/api/public/otel` (>= v3.22.0). It supports "OTLP over HTTP with both HTTP/JSON and HTTP/protobuf"; "gRPC is not supported yet".
  - Auth: Bearer plus a `langfuse-project-id` header.
  - Field mapping:
    - input ← `langfuse.observation.input`, `gen_ai.prompt`, `input.value`, `mlflow.spanInputs`, `gen_ai.tool.call.arguments`
    - output ← analogous (`gen_ai.completion`, `output.value`, …)
    - model ← `gen_ai.request.model`, `gen_ai.response.model`, `llm.model_name`
    - usage ← `gen_ai.usage.*`, `llm.token_count.*`
    - modelParameters ← `gen_ai.request.*`, `llm.invocation_parameters.*`
  - `langfuse.*` attributes take precedence. The page does not list `gen_ai.input.messages`.
  - Source: [Langfuse OTel docs](https://langfuse.com/integrations/native/opentelemetry)
  - Contrasting evidence: Laminar's matrix reports Langfuse maps all four fields (kind, model, tokens, messages) for GenAI and OpenInference. Its mapper checks a type override, then the OpenInference kind, then the GenAI operation, and ignores `traceloop.span.kind` — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)
- **Phoenix:**
  - OTLP/HTTP is at `http://<host>:6006/v1/traces` (same port as the UI, protobuf) and gRPC at 4317.
  - Since 15.10.0 (release note 15 May 2026) it converts `gen_ai.*` to OpenInference at ingest: `gen_ai.input.messages` → `llm.input_messages.*`, `gen_ai.output.messages` → `llm.output_messages.*`, and `gen_ai.system_instructions` → a synthetic system message.
  - Sources: [Phoenix release note](https://arize.com/docs/phoenix/release-notes/05-2026/05-15-2026-otel-semconv-conversion), [Phoenix self-hosting config](https://arize.com/docs/phoenix/self-hosting/configuration)
  - Phoenix 22.1.0 uses a converter pinned to semconv v1.41.1. It does not assign kinds for every newer operation, and OpenLLMetry agent and tool spans showed as UNKNOWN — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)
- **Project context (checked in repo):** `requirements.lock` already pins `opentelemetry-api==1.45.2` (transitive) plus `fastapi` and `duckdb`. No `protobuf`, `opentelemetry-proto` or `opentelemetry-sdk` is present — local check of `requirements.lock`.

### Inferences
- **Collector + file exporter route (zero receiver code):**
  - The customer, or the tester's docker-compose, runs `otelcol-contrib` with the `otlp` receiver and the `file` exporter (format JSON, one `ExportTraceServiceRequest` per line).
  - The tester then imports the JSONL file with stdlib `json`.
  - The same OTLP-JSON shape is what a direct `/v1/traces` JSON receiver would get, so one parser serves both.
  - The file-exporter config details come from general Collector knowledge and were not fetched this session. Verify them before documenting.
- Langfuse and Phoenix both normalize to their own internal field set at ingest. This is the established pattern, and a tester should do the same: store raw span JSON, plus a normalized row.
- Accepting only `application/json` on `/v1/traces` avoids the protobuf dependency. However, Python/JS SDK exporters default to `http/protobuf`, so customers would need `OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json`. That is an explicit-config footgun, and a Collector in front solves it.

### Gaps
- I found no first-party doc on a stdlib-only OTLP JSON receiver. The design above is derived from the OTLP spec.
- I did not fetch the Collector `fileexporter` README this session (rotation, `format: json` and compression options are unverified here).

## 5. Privacy considerations, plus the recommendation for the MVP (ingest vs import vs skip; attribute subset; emitting spans)

### Takeaway
Prompt and completion capture is opt-in by spec and off by default in every major instrumentor. Customers in proprietary environments will usually have *no content* in traces unless they deliberately enable it, so trace-derived test cases depend on customer consent. Recommendation: for the MVP, **import OTLP-JSON trace exports (file upload / Collector file-exporter output)** with a tolerant multi-vocabulary mapper. Defer a live `/v1/traces` receiver, and optionally emit GenAI spans plus `gen_ai.evaluation.result` events from test runs behind an env flag.

### Cited Findings
- The spec warns that message attributes are sensitive. Instrumentations "SHOULD NOT capture them by default". The default is `NO_CONTENT`, and the spec recommends external storage with `_ref` URIs in production — [gen-ai-spans.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/gen-ai-spans.md), [client-inference.md](https://raw.githubusercontent.com/open-telemetry/semantic-conventions-genai/main/docs/gen-ai/client-inference.md)
- In Laminar's tests, default capture did not include messages — [Laminar](https://laminar.sh/article/opentelemetry-genai-semantic-conventions)
- The official OpenAI instrumentor defaults to `no_content` — [PyPI](https://pypi.org/project/opentelemetry-instrumentation-genai-openai/)
- OpenInference JS dual-write derives `gen_ai.*` "from the already-masked OpenInference attributes", so OpenInference's masking config applies upstream of export — [PR #4385](https://github.com/Arize-ai/openinference/pull/4385)
- OTLP ingest endpoints can carry 64 MiB bodies and must handle gzip, which sets the resource limits for any receiver — [OTLP spec](https://opentelemetry.io/docs/specs/otlp/)

### Inferences (recommendation, for the report writer)
- **MVP choice: import, not live ingest.**
  - Add a single "import traces" path that accepts OTLP-JSON (`{"resourceSpans":[{"scopeSpans":[{"spans":[...]}]}]}`, single document or JSONL as produced by the Collector file exporter). Parse it with stdlib `json` into DuckDB.
  - Rationale: no new dependency (no protobuf), works air-gapped, the customer controls exactly what leaves their environment (privacy), and the same parser can back a later `POST /v1/traces` (JSON) endpoint.
  - Skipping tracing entirely is defensible for the MVP if test cases are already authored manually. Import is the cheapest path that adds value.
  - Defer live OTLP/HTTP protobuf ingest. It needs `opentelemetry-proto`/`protobuf`, auth, size limits and gzip handling, and is only worth it once customers ask for continuous capture.
  - Ponytail-style note for implementers: the ceiling is OTLP-JSON only, and the upgrade path is adding `application/x-protobuf` decoding via `opentelemetry-proto` on the same endpoint.
- **Span selection:** keep spans where `gen_ai.operation.name` ∈ {`chat`, `text_completion`, `generate_content`}, OR `openinference.span.kind` = `LLM`, OR (vLLM) span name `llm_request`. Optionally keep the root `invoke_agent` or OpenInference `AGENT`/`CHAIN` spans for end-to-end cases.
- **Attribute subset → test-case schema (first match wins):**

  | Test-case field | Primary (GenAI) | Fallbacks |
  |---|---|---|
  | prompt | `gen_ai.input.messages` (structured or JSON string) + `gen_ai.system_instructions` | `input.value`; `llm.input_messages.{i}.message.content`; legacy `gen_ai.prompt.{i}.content` / `gen_ai.prompt`; `traceloop.entity.input` |
  | expected answer (seed) | `gen_ai.output.messages[*].parts[type=text].content` | `output.value`; `llm.output_messages.{i}.message.content`; `gen_ai.completion*`; `traceloop.entity.output` |
  | model | `gen_ai.response.model` (actual) / `gen_ai.request.model` (requested) | `llm.model_name`; parse span name `{op} {model}` |
  | provider | `gen_ai.provider.name` | `gen_ai.system`; `llm.provider`/`llm.system` |
  | latency | span `endTimeUnixNano − startTimeUnixNano` | `gen_ai.latency.e2e` (vLLM); TTFT: `gen_ai.response.time_to_first_chunk` or `gen_ai.latency.time_to_first_token` |
  | input tokens | `gen_ai.usage.input_tokens` | `gen_ai.usage.prompt_tokens`; `llm.token_count.prompt` |
  | output tokens | `gen_ai.usage.output_tokens` | `gen_ai.usage.completion_tokens`; `llm.token_count.completion` |
  | params | `gen_ai.request.temperature`, `top_p`, `max_tokens`, `seed` | `llm.invocation_parameters` (JSON) |
  | finish reason | `gen_ai.response.finish_reasons[0]` | `llm.output_messages.0.message.finish_reason` (unverified key) |
  | provenance | `traceId`, `spanId`, `gen_ai.conversation.id`, `gen_ai.response.id` | `session.id` |

  - The traced output is the *observed* answer, not ground truth. Store it as a candidate expected answer requiring human confirmation, or as a regression baseline.
  - Spans without content (the default) should become "skeleton" cases (model, params, latency, tokens) or be rejected with a clear message telling the customer to enable `*_CAPTURE_*CONTENT`.
- **Emitting the tester's own spans (b):**
  - Per test-case call, emit a CLIENT span named `chat {model}` with `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`/`output_tokens`, `gen_ai.response.finish_reasons` and `server.address`. Leave content attributes off unless opted in, mirroring the spec default.
  - For each scorer, attach a `gen_ai.evaluation.result` event parented to that span, with `gen_ai.evaluation.name`, `score.value`, `score.label` and `explanation`.
  - Wrap a run in an INTERNAL parent span (e.g. `invoke_workflow <suite>` / `gen_ai.agent.name=<suite>`, or a plain `test_run` span) so the whole run is one trace.
  - Propagate W3C `traceparent` on HTTP calls to the system under test, so the customer's own instrumented spans (and vLLM's `llm_request`) nest under the tester's span.
  - This requires `opentelemetry-sdk` + `opentelemetry-exporter-otlp-proto-http` (new deps; `opentelemetry-api` is already transitively present). Make it opt-in via standard `OTEL_EXPORTER_OTLP_ENDPOINT` and no-op when unset. It is a good post-MVP item.
- **Privacy defaults for the tester:**
  - Imported content stays local (self-hosted DuckDB).
  - Offer redaction or field-drop on import.
  - Never export content in emitted spans by default.
  - Record which capture mode the source used (presence or absence of message attributes) so test cases built from redacted traces are flagged.

### Gaps
- I found no sources on tools that build test cases from traces specifically (e.g. Langfuse/Phoenix "dataset from traces" features). They were not researched in this pass.
- Legal and compliance specifics (GDPR/PII handling for captured prompts) were not researched.
