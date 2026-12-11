# Local / self-hosted LLM inference servers: OpenAI-compatible APIs and quirks relevant to automated reliability testing

Research date: 2026-12-11. Sources are the live "latest" docs pages fetched on that date (vLLM "latest developer preview", NIM LLM 2.1.7, Ollama docs.ollama.com plus the legacy GitHub docs/api.md, llama.cpp `tools/server/README.md` on master, LM Studio docs, SGLang docs.sglang.io). Pages were read through a summarizing fetch tool, so treat exact version numbers quoted below as "as stated on the page on 2026-12-11" and re-check before hard-coding them. Budget limits meant LocalAI, KoboldCpp, Jan, LiteLLM proxy, TensorRT-LLM `trtllm-serve` and the Triton OpenAI frontend were **not** verified in this pass (see Gaps).

## Comparison matrix (summary)

### Takeaway
Only the core of `/v1/chat/completions` is portable: `model`, `messages`, `temperature`, `top_p`, `max_tokens`, `stop`, `stream`, `seed` (accepted nearly everywhere, but with different guarantees). Logprobs, `n>1`, `response_format: json_schema`, model identity/digest, timing data, health and metrics all need per-server handling. Model identity is the weakest point for comparability: no server returns a content digest in the OpenAI-shaped response, so the tester must call a native endpoint (Ollama `/api/tags`, llama.cpp `/props`, vLLM `/v1/models` + `/version`, NIM `/v1/metadata` + `/v1/version`).

### Cited Findings

| Server (doc version seen) | Default port (examples) | /v1/chat | /v1/completions | /v1/models | /v1/embeddings | /v1/responses | `seed` | logprobs | Structured output | n>1 | Native identity/version source | Health | Metrics | Auth |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Ollama | 11434 | yes | yes | yes | yes | yes, stateless only (v0.13.3+) | yes (OpenAI + native `options.seed`) | **No on /v1**. Native `/api/chat` has `logprobs`/`top_logprobs` | `response_format` on /v1. Native `format: "json"` or JSON schema | **No** (`n` unsupported) | `/api/tags`, `/api/ps` (`digest`, `quantization_level`), `/api/show`, `/api/version` | none documented (gap) | none documented (gap) | key ignored locally |
| vLLM (latest dev preview) | 8000 | yes | yes | yes (+`root`, `max_model_len`) | yes | yes (+ retrieve/cancel) | yes. V1 defaults seed to 0 | yes + `prompt_logprobs` | `response_format` json_schema / structural_tag; `structured_outputs` extra_body (choice/regex/json/grammar/structural_tag); `guided_*` **removed in v0.12.0** | yes (gap: not re-verified) | `/v1/models` (`root`, `max_model_len`), `/version` | `/health`, `/health_generate` | `/metrics` | `--api-key`, only `/v1`, `/v2`, `/inference`, `/cohere` prefixes |
| llama.cpp `llama-server` | README says **9931** (historically 8080; check) on 127.0.0.1 | yes | yes | yes (`meta.n_ctx_train`, `n_vocab`) | yes (needs pooling ≠ none) | yes (translated to chat) | yes (`-s`, per-request `seed`; default -1 = random) | native `n_probs`; OAI fields not verified | `response_format` (json + schema), native `grammar` (GBNF) / `json_schema` | native `n_cmpl` on `/completion`; chat n not verified | `/props` (`model_path`, `build_info`) | `/health` (public, 503 while loading) | `/metrics` only with `--metrics` | `--api-key` / `LLAMA_API_KEY` |
| LM Studio | 1234 | yes | yes | yes | yes | yes | yes (in param list) | not listed | separate page (gap) | not listed | native REST API (TTFT, tok/s, quantization) | gap | gap | placeholder key in examples |
| HF TGI | n/a | yes (legacy) | – | – | – | – | – | – | – | – | – | – | – | – |
| | **Maintenance mode since 2025-12-11; HF recommends vLLM/SGLang (llama.cpp/MLX locally)** | | | | | | | | | | | | | |
| SGLang | 30000 | yes (gap: details) | gap | gap | gap | gap | per-request `sampling_seed` | gap | gap | gap | gap | gap | gap | gap |
| NVIDIA NIM for LLMs 2.1.7 (vLLM or SGLang inside) | 8000 | yes (streaming, tools) | yes | yes | gap | yes (+retrieve/cancel) | gap (see `/docs` OpenAPI) | gap | gap | gap | `/v1/metadata`, `/v1/version` | `/v1/health/live`, `/v1/health/ready` | `/v1/metrics` | `x-api-key` not validated |

Row sources: Ollama — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility), [Ollama /api/chat](https://docs.ollama.com/api/chat), [Ollama docs/api.md](https://raw.githubusercontent.com/ollama/ollama/main/docs/api.md). vLLM — [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/), [vLLM OpenAI-compatible server](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/), [vLLM structured outputs](https://docs.vllm.ai/en/latest/features/structured_outputs/), [vLLM reproducibility](https://docs.vllm.ai/en/latest/usage/reproducibility/). llama.cpp — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md). LM Studio — [LM Studio OpenAI compat](https://lmstudio.ai/docs/developer/openai-compat), [LM Studio chat completions](https://lmstudio.ai/docs/developer/openai-compat/chat-completions). TGI — [TGI README](https://github.com/huggingface/text-generation-inference), [HF Endpoints TGI engine doc](https://github.com/huggingface/hf-endpoints-documentation/blob/main/docs/source/engines/tgi.md). SGLang — [SGLang deterministic inference](https://docs.sglang.io/advanced_features/deterministic_inference.html). NIM — [NIM LLM API reference](https://docs.nvidia.com/nim/large-language-models/latest/api-reference.html).

### Inferences
- A reliability tester can safely send a "portable core" request (`model`, `messages`, `temperature`, `top_p`, `max_tokens`, `stop`, `seed`, `stream=false`) to every server above. Everything else should be feature-detected or set per server profile.
- Do not send `n>1` portably: Ollama rejects or ignores it. Make repeated single calls instead. That also gives per-sample latency.

### Gaps
- SGLang endpoint and parameter list, NIM parameter list (NIM points to its live `/docs` OpenAPI explorer), and LM Studio structured-output and auth pages were not fetched.

## Supported endpoints and streaming

### Takeaway
Every server checked exposes `/v1/chat/completions` and `/v1/models`, and most now expose `/v1/responses`. Chat Completions is still the safest common denominator, because Responses support is partial: Ollama's is stateless only, and llama.cpp translates Responses requests into chat requests.

### Cited Findings
- Ollama's OpenAI-compatible surface is `/v1/chat/completions`, `/v1/completions`, `/v1/models`, `/v1/models/{model}`, `/v1/embeddings`, the audio routes, and `POST /v1/responses` (added in v0.13.3). For Responses, "Only the non-stateful flavor is supported": `previous_response_id`, `conversation` and `truncation` are unsupported — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- Ollama `/v1/completions` accepts only a string `prompt`. `best_of`, `echo`, `logit_bias`, `user` and `n` are unsupported — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- Ollama's native `POST /api/chat` streams by default (`stream` defaults to `true`). It also takes `keep_alive`, `think`, `format`, `options` (including `seed`, `temperature`, `num_ctx`, `num_predict`), `logprobs` and `top_logprobs` — [Ollama /api/chat](https://docs.ollama.com/api/chat)
- vLLM serves `/v1/completions`, `/v1/chat/completions`, `/v1/chat/completions/batch`, `/v1/responses` (+ `/{response_id}`, `/{response_id}/cancel`), `/v1/embeddings` and the audio routes. It also serves Anthropic `/v1/messages`, Cohere-style rerank/embed, `/tokenize`, `/detokenize`, `/version`, `/load`, `/health`, `/health_generate` and `/metrics` — [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/)
- llama-server advertises "OpenAI API compatible chat completions, responses, and embeddings routes". Its native `/completion` endpoint "is **not** OAI-compatible" — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- llama-server's `/v1/responses` "works by converting Responses request into Chat Completions request". It has an `extra_params` escape hatch for "llama.cpp parameters that the Responses API has no field for, such as `seed`, `min_p` or `repeat_penalty`" — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- llama-server `/v1/embeddings` "requires that the model uses a pooling different than type `none`", and embeddings are L2-normalized — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- LM Studio lists `GET /v1/models`, `POST /v1/responses`, `POST /v1/chat/completions`, `POST /v1/embeddings` and `POST /v1/completions`. Examples use `http://localhost:1234/v1` — [LM Studio OpenAI compat](https://lmstudio.ai/docs/developer/openai-compat)
- NIM for LLMs 2.1.7 says its inference endpoints are "served by vLLM or SGLang": `/v1/chat/completions` ("Supports streaming and tool calling"), `/v1/completions`, `/v1/responses` (+ retrieve/cancel), Anthropic `/v1/messages`, `/v1/models`, `/tokenize`, `/detokenize` — [NIM LLM API reference](https://docs.nvidia.com/nim/large-language-models/latest/api-reference.html)

### Inferences
- Because NIM 2.x wraps vLLM or SGLang, a vLLM-compatible profile probably covers most NIM request behavior. NIM's management endpoints (`/v1/health/*`, `/v1/metadata`, `/v1/version`, `/v1/metrics`) still differ from vLLM's (`/health`, `/version`, `/metrics`).
- For a Python/httpx tester, target Chat Completions (non-streaming for scoring, optional streaming for TTFT measurement). Treat `/v1/responses` as optional.

### Gaps
- SGLang's exact OpenAI route list was not fetched (examples use port 30000 and a native `/generate`).
- `stream_options.include_usage` support was confirmed only for Ollama.

## Determinism, seed and reproducibility

### Takeaway
`seed` is accepted widely, but bitwise reproducibility at temperature 0 is **not** guaranteed by default on batching servers (vLLM, SGLang, llama.cpp with prompt cache). vLLM and SGLang each have an opt-in batch-invariant or deterministic mode. Reproducibility also depends on the exact hardware and engine version. The tester should therefore record engine version and hardware, and measure noise empirically instead of assuming determinism.

### Cited Findings
- vLLM V1: "the `seed` parameter defaults to `0` which sets the random state for each worker", so results are consistent across runs even at `temperature > 0`, and the seed cannot be unset — [vLLM reproducibility](https://docs.vllm.ai/en/latest/usage/reproducibility/)
- vLLM: for online serving, the only listed way to get reproducibility is enabling **batch invariance** (outputs "insensitive to scheduling"). Offline mode can also use `VLLM_ENABLE_V1_MULTIPROCESSING=0` — [vLLM reproducibility](https://docs.vllm.ai/en/latest/usage/reproducibility/)
- vLLM: "vLLM only provides reproducibility when it runs on the same hardware and the same vLLM version." — [vLLM reproducibility](https://docs.vllm.ai/en/latest/usage/reproducibility/)
- vLLM applies the model repo's `generation_config.json` sampling defaults unless launched with `--generation-config vllm`. Two vLLM deployments of the same model can therefore have different default sampling when the client omits parameters — [vLLM OpenAI-compatible server](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/)
- SGLang: "Even with `temperature=0`, standard LLM inference can produce different outputs". Deterministic mode is enabled with `--enable-deterministic-inference`, supported on the `flashinfer`, `fa3`, `fa4`, `triton`, `ascend` and `intel_xpu` attention backends. Per-request `sampling_seed` "takes effect even without `--enable-deterministic-inference`", and with the flag the default seed is 42 — [SGLang deterministic inference](https://docs.sglang.io/advanced_features/deterministic_inference.html)
- SGLang's page has an internal inconsistency on radix-cache support for FlashInfer in deterministic mode: the prose says radix cache works only with fa3, fa4, triton and ascend, while the feature table lists FlashInfer as not supporting it — [SGLang deterministic inference](https://docs.sglang.io/advanced_features/deterministic_inference.html)
- llama-server: `-s, --seed` "RNG seed (default: -1, use random seed for -1)". The per-request `seed` also defaults to -1 (random). With `cache_prompt`, "the logits are **not** guaranteed to be bit-for-bit identical for different batch sizes" and "enabling this option can cause nondeterministic results" — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- Ollama documents `seed` for "reproducible outputs". Its chat example "Chat request (Reproducible outputs)" sets `"seed": 101, "temperature": 0` in `options` — [Ollama docs/api.md](https://raw.githubusercontent.com/ollama/ollama/main/docs/api.md). `seed` is also listed as supported on `/v1/chat/completions` — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- LM Studio lists `seed` among supported chat-completions payload parameters — [LM Studio chat completions](https://lmstudio.ai/docs/developer/openai-compat/chat-completions)

### Inferences
- Recommended tester policy: always send an explicit `seed` and `temperature`, plus `top_p` (and, via `extra_body` where supported, `top_k`). That overrides server-side defaults such as vLLM's `generation_config.json`.
- Store the run's server-side determinism flags as metadata when the client can supply them; the API does not report them. Then run N repeated identical requests to estimate a per-endpoint noise floor. This fits the project's existing "noise-aware comparison" direction.
- llama.cpp's default random seed (-1) means omitting `seed` produces fresh randomness on every call, even for single-user local tests.

### Gaps
- No vendor doc fetched states the throughput cost of vLLM batch invariance or SGLang deterministic mode.
- The exact vLLM batch-invariance env var or flag name was not confirmed on the fetched page; it links to a separate batch-invariance doc.
- Whether Ollama is bitwise-reproducible with seed + temperature 0 across parallel requests (`OLLAMA_NUM_PARALLEL` > 1) was not verified.

## Logprobs / top_logprobs

### Takeaway
vLLM supports OpenAI logprobs plus `prompt_logprobs`. Ollama supports logprobs **only on its native API**, not on `/v1`. llama.cpp's native API uses `n_probs`. Logprob-based metrics therefore need per-server adapters or must be optional.

### Cited Findings
- Ollama `/v1`: logprobs are listed as unsupported for both chat and completions — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- Ollama native `/api/chat` takes `logprobs` (bool) and `top_logprobs` (int) and returns a `logprobs` array — [Ollama /api/chat](https://docs.ollama.com/api/chat)
- vLLM lists `prompt_logprobs: int | None` for Completions and Chat. `logprob_token_ids` "Requires `logprobs=True`" — [vLLM OpenAI-compatible server](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/)
- llama-server native `n_probs`: "If greater than 0, the response also contains the probabilities of top N tokens for each generated token." — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- LM Studio's chat-completions parameter list (`model, top_p, top_k, messages, temperature, max_tokens, stream, stop, presence_penalty, frequency_penalty, logit_bias, repeat_penalty, seed`) does not include `logprobs` — [LM Studio chat completions](https://lmstudio.ai/docs/developer/openai-compat/chat-completions)

### Inferences
- Treat logprobs as a capability flag that is probed at connection time: send `logprobs=true, top_logprobs=1, max_tokens=1` and check whether `choices[0].logprobs` is non-null.

### Gaps
- Whether llama-server's OAI chat endpoint maps `logprobs`/`top_logprobs` was not visible in the fetched README sections. Prior knowledge says it does, but this is unverified here.
- NIM, SGLang and LM Studio logprob support was not verified.

## Structured output, grammars and tool calling

### Takeaway
`response_format: {"type":"json_schema", ...}` is the most portable structured-output request: vLLM, llama.cpp and Ollama `/v1` accept a `response_format`. Engine-native features differ: vLLM `structured_outputs` (choice/regex/grammar), llama.cpp GBNF `grammar`, Ollama native `format` (schema object). vLLM's old `guided_*` fields are gone. Tool calling works broadly but depends on templates and flags.

### Cited Findings
- vLLM structured outputs: modes `choice`, `regex`, `json`, `grammar` and `structural_tag`, passed as `extra_body={"structured_outputs": {...}}`. `response_format` supports `"type": "json_schema"` and `"structural_tag"`. Backends are `auto` (default), `xgrammar` and `guidance`; `outlines` is also mentioned for regex. `lm-format-enforcer` was removed in v0.35.0 — [vLLM structured outputs](https://docs.vllm.ai/en/latest/features/structured_outputs/)
- vLLM: the deprecated `guided_json`, `guided_regex`, `guided_choice`, `guided_grammar`, `guided_whitespace_pattern`, `structural_tag` (old field) and `guided_decoding_backend` were "removed in v0.12.0" — [vLLM structured outputs](https://docs.vllm.ai/en/latest/features/structured_outputs/)
- vLLM tool calls: `parallel_tool_calls=false` limits output to zero or one tool call. With `true` (default), multiple calls "are not guaranteed" and depend on the model — [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/)
- llama-server: `response_format` supports plain JSON and schema-constrained JSON, including the OpenAI `json_schema` wrapper. The native `/completion` has `grammar` (GBNF) and `json_schema`. A bad grammar yields `invalid_request_error` 400 "Failed to parse grammar" — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- llama-server tool use: "Function calling / tool use for ~any model". OpenAI-style function calling requires the Jinja template engine, `--jinja`, which is enabled by default per the flag description — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- llama-server returns reasoning in a `reasoning_content` field, "similar to Deepseek API" — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- Ollama `/v1/chat/completions` supports `response_format` and `tools` but **not** `tool_choice` — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility). Native `format` accepts `"json"` or a JSON schema object — [Ollama /api/chat](https://docs.ollama.com/api/chat)
- NIM `/v1/chat/completions` "Supports streaming and tool calling" — [NIM LLM API reference](https://docs.nvidia.com/nim/large-language-models/latest/api-reference.html)

### Inferences
- Reliability tests of "format adherence" should record whether constrained decoding was active. A schema-valid output under `json_schema` + xgrammar measures the engine, not the model. Ideally run both constrained and unconstrained variants, or at least label them.
- Do not rely on `tool_choice` portably (Ollama ignores or rejects it). Do not rely on `parallel_tool_calls` semantics.
- Reasoning models put chain-of-thought in non-standard fields (`reasoning_content` on llama.cpp; `message.thinking` on Ollama native). Parsers should strip or record these separately rather than scoring them as the answer.

### Gaps
- Whether `response_format: {"type":"json_object"}` is accepted by vLLM was not mentioned on the fetched page.
- SGLang, NIM and LM Studio structured-output specifics were not fetched. NIM historically used an `nvext` extension for guided decoding; this is unverified for 2.x.

## Model identity and version reporting

### Takeaway
The OpenAI `model` field echoes a name or alias, not a version. For comparability, the tester needs a native call per server. Ollama gives a content `digest` plus `quantization_level` via `/api/tags` or `/api/ps`. vLLM gives `root` (the HF repo or path loaded), `max_model_len` and `/version`. llama.cpp gives `/props` `model_path` + `build_info`. NIM gives `/v1/metadata` and `/v1/version`. No checked doc mentions `system_fingerprint` being populated.

### Cited Findings
- Ollama `/v1/models`: `created` "reflects when the model was last modified", and `owned_by` is the Ollama username, defaulting to `"library"` — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- Ollama `GET /api/tags` per model: `name`, `model`, `modified_at`, `size`, `digest`, and `details` {`parent_model`, `format`, `family`, `families`, `parameter_size`, `quantization_level`}. `GET /api/ps` (loaded models) has `name`, `model`, `size`, `digest`, `details`, `expires_at`, `size_vram` — [Ollama docs/api.md](https://raw.githubusercontent.com/ollama/ollama/main/docs/api.md)
- Ollama `POST /api/show` (`model`, optional `verbose`) returns `modelfile`, `parameters`, `template`, `license` (deprecated, use `licenses`), `details`, `model_info` (e.g. `general.architecture`) and `capabilities`, but **no `digest`** — [Ollama docs/api.md](https://raw.githubusercontent.com/ollama/ollama/main/docs/api.md)
- Ollama `GET /api/version` returns `{"version": "..."}` — [Ollama docs/api.md](https://raw.githubusercontent.com/ollama/ollama/main/docs/api.md)
- vLLM `/v1/models` model cards include `id`, `object`, `created`, `owned_by: "vllm"`, `root` (loaded path or HF repo; can be `null`), `parent`, `max_model_len` (from `--max-model-len` or the model config) and `permission` — [freeCodeCamp vLLM tutorial](https://www.freecodecamp.org/news/how-to-scale-llm-inference-for-ai-agents-using-vllm/) (secondary). Example of `root: null` and the field list are also in [vLLM production-stack issue #1049](https://github.com/vllm-project/production-stack/issues/1049)
- Proxies can strip these fields: vLLM production-stack's static-discovery router drops `max_model_len` and `permission` — [production-stack #1049](https://github.com/vllm-project/production-stack/issues/1049). Fastllm-proxy drops `max_model_len`, `root`, `parent` and `permission` — [Fastllm-proxy #18](https://github.com/azrtydxb/Fastllm-proxy/issues/18)
- vLLM exposes `/version` — [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/)
- llama-server `/v1/models`: `id` is the model file path, `owned_by: "llamacpp"`, and `meta` holds e.g. `n_vocab` and `n_ctx_train`. `/props` returns `model_path` and `build_info` (`"b(build number)-(build commit hash)"`) — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- NIM: `/v1/metadata` (deployment metadata) and `/v1/version` ("release and OpenAPI spec version") — [NIM LLM API reference](https://docs.nvidia.com/nim/large-language-models/latest/api-reference.html)
- LM Studio: the native REST API exposes model details, including loaded vs unloaded status, max context and quantization — [LM Studio OpenAI compat](https://lmstudio.ai/docs/developer/openai-compat)

### Inferences
- Proposed comparability fingerprint per run: `{server_kind, server_version, model_id_as_sent, response.model, resolved_artifact, quantization, context_len}`.
  - Ollama: `resolved_artifact` = `/api/tags` `digest`.
  - vLLM: `root` + `/version`. There is no weight hash; the HF revision is not exposed.
  - llama.cpp: `/props` `model_path` + `build_info`.
  - NIM: the `/v1/metadata` blob.
- Mark the fingerprint "weak" when only `/v1/models` is reachable, for example behind a gateway that strips fields.
- Server kind can be detected heuristically from `/v1/models` `owned_by` (`"vllm"`, `"llamacpp"`, `"library"`/username for Ollama) before probing native endpoints.

### Gaps
- `system_fingerprint` behavior was not confirmed for any server. Prior knowledge suggests vLLM and Ollama return it as null or absent and llama.cpp returns a build string, but this is unverified.
- Whether vLLM exposes the HF commit revision anywhere was not found.
- NIM `/v1/metadata` field names were not fetched.

## Token usage, timing metrics, health and Prometheus metrics

### Takeaway
OpenAI-shaped `usage` is standard. Rich timing is server-specific: Ollama native durations in **nanoseconds**, and llama.cpp's `timings` object (ms and tokens/s). Health and metrics paths differ per server and some are opt-in, so the tester should probe a list of paths.

### Cited Findings
- Ollama native response fields: `total_duration`, `load_duration`, `prompt_eval_count`, `prompt_eval_cached_count`, `prompt_eval_duration`, `eval_count`, `eval_duration` (durations in nanoseconds), plus `done`, `done_reason` and `created_at` — [Ollama /api/chat](https://docs.ollama.com/api/chat)
- Ollama `/v1` supports `stream_options.include_usage` — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- llama-server chat responses include a `timings` object with `cache_n` ("number of prompt tokens reused from cache"), `prompt_n`, `prompt_ms`, `predicted_n`, `predicted_ms` and `predicted_per_second`. A `truncated` flag indicates "the context size was exceeded during generation" — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- llama-server `GET /health` is public (no API key check), and `/v1/health` also works. While loading it returns 503 `{"error":{"code":503,"message":"Loading model","type":"unavailable_error"}}`. `/metrics` exists only with `--metrics`; metrics include `llamacpp:prompt_tokens_total`, `llamacpp:tokens_predicted_total` and `llamacpp:requests_processing`. A disabled `/metrics` or `/slots` returns 501 `not_supported_error` — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- vLLM: `/health` checks that the API server and engine processes are alive (liveness). `/health_generate` returns 200 when generation can be served, else 503; it accepts `timeout_s` (default 20 s) and, like `/health`, is not authenticated. `/metrics` is Prometheus-compatible — [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/)
- NIM: `/v1/health/live` (container running), `/v1/health/ready` ("model is loaded and inference is available") and `/v1/metrics` (Prometheus) — [NIM LLM API reference](https://docs.nvidia.com/nim/large-language-models/latest/api-reference.html)
- LM Studio's native REST API reports "Token / Second and Time To First Token (TTFT)" stats — [LM Studio OpenAI compat](https://lmstudio.ai/docs/developer/openai-compat)

### Inferences
- Measure latency client-side as the portable baseline: wall time, and TTFT via streaming. Attach server-reported timings when available. Ollama's `load_duration` is especially important, because a cold model load can dominate the first request and should be excluded or flagged in latency statistics.
- Readiness probe order: NIM `/v1/health/ready` → vLLM `/health_generate` → `/health` (vLLM and llama.cpp) → fall back to `GET /v1/models`.

### Gaps
- No Ollama health or metrics endpoint was documented in the fetched pages. Ollama is commonly probed via `GET /` or `/api/version`; this is unverified.
- Exact vLLM Prometheus metric names were not fetched (the docs link to `/design/metrics/`).

## Limits and quirks: max_tokens, stop, n, context errors, error shapes, auth, ports

### Takeaway
Use `max_tokens`, not `max_completion_tokens`: Ollama's docs list only `max_tokens`. Avoid `n>1`. Expect OpenAI-style `{"error":{...}}` bodies on llama.cpp. Ollama's native error shape is undocumented. Treat API keys as optional everywhere locally, but note that vLLM's `--api-key` leaves non-`/v1` routes open.

### Cited Findings
- Ollama `/v1/chat/completions` supports `max_tokens`. `max_completion_tokens` is not mentioned, and `tool_choice`, `logit_bias`, `user` and `n` are unsupported — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- Ollama local server: "The client requires an API key value, but Ollama ignores it." Examples use `http://localhost:11434/v1/`. The cloud variant uses `OLLAMA_API_KEY` and `https://ollama.com/v1` — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- Ollama native context and length controls are `options.num_ctx` and `options.num_predict` — [Ollama /api/chat](https://docs.ollama.com/api/chat)
- Ollama docs/api.md documents status codes only (e.g. 404 for a missing model on delete) and no error body schema — [Ollama docs/api.md](https://raw.githubusercontent.com/ollama/ollama/main/docs/api.md)
- vLLM `--api-key` / `VLLM_API_KEY` "only authenticates requests to endpoints under the `/v1`, `/v2`, `/inference`, and `/cohere` path prefixes". Other endpoints, including `/invocations`, are unauthenticated — [vLLM OpenAI-compatible server](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/)
- vLLM ignores `user`. `suffix` works only for FIM-capable models. `image_url.detail` is not supported. Anthropic `max_tokens=0` is rejected with 400 — [vLLM OpenAI-compatible server](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/), [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/)
- vLLM's dev-mode endpoints (`VLLM_SERVER_DEV_MODE=1`) are marked insecure for production — [vLLM online serving](https://docs.vllm.ai/en/latest/serving/online_serving/)
- llama-server: "`llama-server` returns errors in the same format as OAI". Examples include an auth error ("Invalid API Key"), `not_supported_error` 501 and `invalid_request_error` 400. `--api-key` accepts a comma-separated list (env `LLAMA_API_KEY`) — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- llama-server's current README states `--port` "default: 9931" and `--host` default `127.0.0.1` — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md). Two separate fetches returned 9931. This conflicts with the long-standing default of 8080 seen in older docs and tutorials, so the tester should not hard-code the port.
- llama-server native `/completion` supports multiple completions per prompt via `n_cmpl` — [llama-server README](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md)
- NIM: "NIM does not validate the `x-api-key` header". Examples use `http://localhost:8000` — [NIM LLM API reference](https://docs.nvidia.com/nim/large-language-models/latest/api-reference.html)
- LM Studio examples use `api_key="lm-studio"` with `http://localhost:1234/v1` — [LM Studio chat completions](https://lmstudio.ai/docs/developer/openai-compat/chat-completions)
- SGLang examples use port 30000 — [SGLang deterministic inference](https://docs.sglang.io/advanced_features/deterministic_inference.html)

### Inferences
- Error normalization: parse `{"error": {"message", "type", "code"}}` when present. Otherwise fall back to the HTTP status + raw text (Ollama native, vLLM FastAPI validation errors). Classify context overflow by status 400 + message keywords, because no cross-server error code exists.
- Ollama silently truncates to `num_ctx` (a model-dependent default) rather than erroring. Long-prompt tests against Ollama should set `options.num_ctx` explicitly via the native API, or verify `prompt_eval_count`. This is an inference from the `num_ctx` option plus common reports, and was not confirmed in the fetched docs.
- Always send a non-empty dummy API key so the OpenAI SDK or httpx defaults don't fail. Send a real key only when the user configures one.

### Gaps
- Exact llama.cpp context-overflow error type (believed to be `exceed_context_size_error` with `n_prompt_tokens`/`n_ctx`) was not in the fetched portions.
- vLLM's context-length error message and `max_completion_tokens` alias handling were not verified.
- `stop` sequence semantics (whether the stop string is included, max count) were not compared.

## Enterprise on-prem usage and recommended client approach

### Takeaway
For new on-prem GPU serving, the documented direction is vLLM or SGLang, either directly or packaged via NVIDIA NIM, which now runs vLLM or SGLang underneath. TGI is in maintenance mode. Ollama, llama.cpp and LM Studio are the common developer and edge options. The recommended client is a plain OpenAI-compatible Chat Completions client with base-URL configuration, plus thin per-server adapters for identity, health, logprobs and timings.

### Cited Findings
- TGI README: "text-generation-inference is now in maintenance mode". Only minor bug fixes, docs and lightweight maintenance PRs are accepted. HF recommends vLLM, SGLang and local engines such as llama.cpp or MLX — [TGI README](https://github.com/huggingface/text-generation-inference)
- HF Inference Endpoints docs: TGI has been in maintenance mode since 12/11/2025, with a migration guide recommending vLLM or SGLang — [HF Endpoints TGI engine doc](https://github.com/huggingface/hf-endpoints-documentation/blob/main/docs/source/engines/tgi.md)
- A third-party page reports TGI's last release as v3.3.7 and says existing deployments still serve OpenAI-compatible `/v1/chat/completions` — [tokenminning.ai TGI](https://tokenminning.ai/self-hosting/tgi) (secondary). Another blog claims the repo is archived; this is not confirmed by official sources.
- NIM for LLMs (2.1.7) inference endpoints are "served by vLLM or SGLang". Some routes require minimum vLLM versions (e.g. `/inference/v1/generate` needs vLLM 0.11.1+ and, on vLLM 0.30.0+, `--enable-scale-out`) — [NIM LLM API reference](https://docs.nvidia.com/nim/large-language-models/latest/api-reference.html)
- LM Studio documents reuse of existing OpenAI client libraries by changing the base URL — [LM Studio OpenAI compat](https://lmstudio.ai/docs/developer/openai-compat)
- Ollama documents the OpenAI SDK with `base_url="http://localhost:11434/v1/"` and a placeholder key — [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)

### Inferences
- For a Python/httpx tester:
  - Implement one OpenAI Chat Completions request path (no SDK dependency needed).
  - Add a `server_kind` auto-detect step: `/v1/models` `owned_by`, then probes of `/api/version` (Ollama), `/props` (llama.cpp), `/version` (vLLM) and `/v1/metadata` (NIM).
  - Add small per-kind adapters only for metadata, health and optional extras.
- Treat TGI as legacy: support it only through the generic OpenAI path, with no native adapter.
- Because NIM wraps vLLM or SGLang, determinism caveats from those engines apply to NIM too.

### Gaps
- No quantitative enterprise adoption data was gathered; the claims above rest on vendor docs only.
- **Not researched in this pass (unverified):** LocalAI (believed default port 8080, OpenAI-compatible, llama.cpp/vLLM backends), KoboldCpp (believed port 5001, KoboldAI + OpenAI APIs), Jan (believed local server on port 1337), LiteLLM proxy (gateway; believed default port 4000, normalizes errors, can drop or translate params via `drop_params`), TensorRT-LLM `trtllm-serve`, and the Triton OpenAI-compatible frontend. A follow-up pass should verify these from localai.io, the KoboldCpp wiki, jan.ai docs, docs.litellm.ai, and NVIDIA TensorRT-LLM/Triton docs.
- The Ollama version numbers quoted from the compatibility page (v0.13.3 for `/v1/responses`; v0.40.8 and v0.40.12 for audio) were read through a summarizer and are not independently verified.
