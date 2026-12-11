# How open-source LLM eval frameworks connect to the system under test (targets / providers / model adapters)

Research date: 2026-12-11. The sources are official doc pages fetched on that date, plus a few GitHub issues and PRs. Snippets are copied from the docs, though some were re-flowed by the fetch tool. Anything I could not fetch and check is under "Gaps".

---

## 1. promptfoo: HTTP provider, Python provider, exec provider, custom JS provider, OpenAI-compatible providers, red-team targets

### Takeaway
promptfoo has the most complete integration surface of any framework here. It offers four adapter types with one response contract (`{output | error, tokenUsage, cost, cached, metadata...}`):
- a declarative HTTP template, with transforms, sessions, auth, TLS/mTLS, raw-request mode, streaming and retries;
- a Python `call_api(prompt, options, context)` callable that runs in persistent worker processes;
- an `exec:` shell command that reads argv and returns stdout;
- a JS class with `callApi`.

OpenAI-compatible local servers are reached by pointing `openai:chat:<model>` at `apiBaseUrl`. Red-team "targets" reuse the same provider objects.

### Cited Findings

**HTTP provider (the generic "any in-house API" adapter)**
- Setting the provider id to a URL sends an HTTP request to it. `{{prompt}}` is replaced with the rendered prompt. If `body` is an object, the content type is set to `application/json` automatically. Minimal shape: `url: 'https://example.com/generate'`, `method: 'POST'`, `body: { myPrompt: '{{prompt}}' }`, `transformResponse: 'json.output'`. Other runtime vars can be templated too, e.g. `evaluation_id: '{{evaluationId}}'`. — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Request transforms come in three forms: a string template (`transformRequest: '{"text": "{{prompt}}"}'`), an inline JS function (`(prompt, vars, context) => ...`), or a file (`'file://transforms/request.js:transformRequest'`). — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Response transforms come in two forms: a JS expression over `json`, `text` and `context` (e.g. `transformResponse: 'json.choices[0].message.content'`), or a file parser `module.exports = (json, text) => {...}`. The transform returns either a string or a `ProviderResponse` with `output` and `tokenUsage {prompt, completion, total}`. The docs are slightly inconsistent: the prose says three arguments, the example shows two. — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Sessions work two ways:
  - Server-side: a `sessionParser` such as `'data.body.responses[0]?.sessionId'` extracts the session id from the response. Header names are lowercased. Later requests use `{{sessionId}}`.
  - Client-side: generate the id per test with `transformVars: '{ ...vars, sessionId: context.uuid }'`.

  — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Supported auth types:
  - `auth: {type: bearer, token: '{{env.API_TOKEN}}'}`
  - API key with `keyName`, `value` and `placement: header|query`
  - `basic` (username/password)
  - OAuth `client_credentials` (`tokenUrl`, `clientId`, `clientSecret`, `scopes`) and the password grant
  - `type: file`, which injects `{{token}}` and `{{expiration}}`
  - `signatureAuth` with `pem`, `jks` or `pfx` keys

  The page I fetched does not cover Digest auth. — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- TLS options are `caPath`, `rejectUnauthorized`, mTLS `certPath`/`keyPath`, and `pfxPath` + `passphrase`. The docs warn that `rejectUnauthorized: false` "should **never** be used in production". — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Raw-request mode: `request: |` takes a full raw HTTP message, or `request: file://path/to/request.txt`, and overrides url, method, headers, body and queryParams. This lets a user paste a request captured from Burp or devtools. — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Streaming: SSE, chunked JSON and chunked transfer encoding are supported through a parser that concatenates `data:` deltas. The docs still recommend non-streaming requests in most cases. — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Retries cover 429, network failures and transient 502/503/504/524. The default is 4 retries with exponential backoff, and `maxRetries: 2` overrides it. `PROMPTFOO_RETRY_5XX=true` retries all 5xx. `validateStatus: 'status >= 200 && status <= 299'` is opt-in: by default every status code is accepted. — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)
- Other options:
  - `queryParams`
  - `multipart.parts` (not allowed with `request`/`body` or GET/HEAD)
  - `tokenEstimation: {enabled: true, multiplier: 1.3}`, on by default in red-team mode
  - WebSocket, which is a separate provider page

  — [promptfoo HTTP provider](https://www.promptfoo.dev/docs/providers/http/)

**Python provider**
- The signature is `def call_api(prompt: str, options: dict, context: dict) -> dict:`. It "must return a dictionary containing `output` or `error`". Optional fields are `tokenUsage`, `cost`, `cached`, `logProbs`, `latencyMs`, `conversationEnded` and `guardrails`. Sync and async are both supported. `context['vars']` holds the test case's vars. Separate hooks exist: `call_embedding_api(prompt, options)` and `call_classification_api(prompt, options)`. Use `file://my_provider.py:generate_response` to call a non-default function name. — [promptfoo Python provider](https://www.promptfoo.dev/docs/providers/python/)
- Config:
  ```yaml
  providers:
    - id: 'file://my_provider.py'
      label: 'My Custom Provider'
      config:
        workers: 4
        timeout: 300000
        pythonExecutable: /path/to/venv/bin/python
  ```
  `config` reaches the script as `options['config']`. — [promptfoo Python provider](https://www.promptfoo.dev/docs/providers/python/)
- Workers are persistent: the script is loaded once per worker, which matters for heavy imports. The default is 1 worker, and `PROMPTFOO_PYTHON_WORKERS` sets the global default. Globals are **not shared across workers**, so stateful conversational flows should use `workers: 1`. The timeout defaults to 300 s (`timeout` in ms, or `REQUEST_TIMEOUT_MS`). A worker that times out is restarted and loses its global state. — [promptfoo Python provider](https://www.promptfoo.dev/docs/providers/python/)

**exec: (shell-command) provider**
- Config is `providers: - 'exec: python chain.py'`, or on the CLI `-r 'exec: python chain.py'`. The script gets 3 positional args: the prompt, the options as a JSON string, and the context as a JSON string. stdout becomes `output`, even if it is JSON, so an `exec:` provider "cannot populate top-level fields such as `guardrails`". The command is launched **without a shell**, so pipes and env expansion are passed literally; wrap them as `exec:bash chain.sh`. — [promptfoo custom script](https://www.promptfoo.dev/docs/providers/custom-script/)

**Custom JS/TS provider**
- The minimum is an `id` method and a `callApi` method:
  ```js
  export default class EchoProvider {
    id = () => 'echo';
    callApi = async (prompt, context, options) => { ... }
  ```
  An optional constructor receives `options.id` and `options.config`. `ProviderResponse` fields are `output`, `error`, `prompt`, `tokenUsage`, `cost`, `cached`, `conversationEnded`, `conversationEndReason`, `guardrails` and `metadata`. A missing or null `output` is treated as an error. `context` contains `vars`, `prompt`, `test`, `originalProvider` and `logger`. — [promptfoo custom JS provider](https://www.promptfoo.dev/docs/providers/custom-api/)
- One file can be registered several times with different `label`/`config`. Built-in caching is available through `cache.set(...)` (TTL) and `promptfoo.cache.fetchWithCache(...)`. The page says nothing about concurrency or delay for custom providers. — [promptfoo custom JS provider](https://www.promptfoo.dev/docs/providers/custom-api/)

**OpenAI-compatible local servers**
- vLLM:
  ```yaml
  providers:
    - id: openai:chat:qwen3-8b
      label: vLLM qwen3-8b
      config:
        apiBaseUrl: http://localhost:8000/v1
        apiKey: token-abc123
  ```
  `apiBaseUrl` must be the `/v1` root. Use `openai:completion:<served-model-name>` for the completions endpoint. `OPENAI_BASE_URL` and `OPENAI_API_KEY` work as env alternatives. — [promptfoo vLLM](https://www.promptfoo.dev/docs/providers/vllm/)
- Llama.cpp, LocalAI and Ollama each have their own provider pages, which I did not fetch. The red-team page gives `ollama:chat:llama3.3` as an example local provider id. — [promptfoo vLLM page sidebar](https://www.promptfoo.dev/docs/providers/vllm/); [promptfoo red-team config](https://www.promptfoo.dev/docs/red-team/configuration/)

**Red-team targets**
- `targets:` uses the same provider objects:
  ```yaml
  targets:
    - id: openai:gpt-5
      label: customer-service-agent
      inputs:
        user_id: 'The user making the request'
  ```
  HTTP targets use `id: https` with `config.url/method/headers/body` and `{{prompt}}`. They can also load `request: file://request.txt`. Python, JS and script targets work as well. — [promptfoo red-team config](https://www.promptfoo.dev/docs/red-team/configuration/)
- Other settings:
  - `purpose` describes the system and tailors attacks; if you leave it out, it is inferred from prompts.
  - `plugins` take `id`, `numTests`, `severity` and `config`.
  - `numTests` defaults to 5 per plugin.
  - `delay` in ms between generation requests; any value above 0 forces concurrency to 1.
  - `maxConcurrency` defaults to 4.
  - `redteam.provider` sets the attacker/grader model separately from the target.
  - Multi-turn strategies include Crescendo, GOAT, Goblin, Hydra and Mischievous User.

  — [promptfoo red-team config](https://www.promptfoo.dev/docs/red-team/configuration/)
- For air-gapped use, `PROMPTFOO_DISABLE_REDTEAM_REMOTE_GENERATION=true` forces fully local attack generation. The docs warn that local generation quality "is generally low". The page names `gpt-5` as the default in its table and `gpt-5.5-2026-04-23` in prose, and does not reconcile the two. — [promptfoo red-team config](https://www.promptfoo.dev/docs/red-team/configuration/)
- The Chatbase guide notes describe per-test conversation threading with `transformVars: '{ ...vars, conversationId: context.uuid }'` plus `stateful: true` on multi-turn strategies. — [secondary: guide notes via issue](https://github.com/lucas-albers-lz4/sre-ai-llm-work/issues/1654)

### Inferences
- A tool that has to cover "arbitrary in-house HTTP APIs" needs about this feature set:
  1. a body template with `{{prompt}}` and `{{vars.*}}`;
  2. a response-extraction expression, where JSONPath or JMESPath is a safe Python substitute for promptfoo's JS expressions;
  3. a session-id extraction rule plus a client-generated UUID option;
  4. bearer, API-key, basic and OAuth client-credentials auth, with secrets referenced from env rather than stored in config;
  5. a CA bundle and mTLS;
  6. retry on 429/5xx with backoff, plus an explicit `validateStatus`.
- "Paste a raw HTTP request" is a high-leverage UX trick for in-house systems. Users capture one request in devtools and mark the `{{prompt}}` slot.
- The `exec:` design (argv = prompt + JSON options + JSON context, stdout = output) is the cheapest way to wrap a CLI or batch system. Its known ceiling is that there is no structured metadata. A tool could accept JSON on stdout when it parses as `{"output":...}`.
- One shared response contract (`output`, `error`, `tokenUsage`, `latencyMs`, `cost`, `cached`, `metadata`) across all adapter types is the reusable core abstraction.

### Gaps
- I did not fetch the Ollama, llama.cpp, LocalAI and WebSocket provider pages, so their exact YAML is unverified.
- The docs I read state no global `maxConcurrency` default for `promptfoo eval` outside red team.
- The HTTP provider page documents no explicit request timeout or rate-limit settings.

---

## 2. DeepEval: custom model, LLMTestCase fields, app evaluation (@observe), local models

### Takeaway
DeepEval connects to a model in one place only: the **judge**, which is a `DeepEvalBaseLLM` subclass or a built-in local or Ollama model. The system under test is never wrapped as a model. Instead, the user's own code produces `LLMTestCase` objects, either by calling the app inline or through `@observe` tracing that turns spans into test cases.

### Cited Findings
- A custom judge model subclasses `DeepEvalBaseLLM` and implements four methods:
  - `get_model_name()`
  - `load_model()`
  - `generate(prompt) -> str`, or `generate(prompt, schema: BaseModel) -> BaseModel`
  - `a_generate(...)`, the async version

  When a schema is passed, the method "must return an instance of that Pydantic schema". Otherwise metrics fail with "Evaluation LLM outputted an invalid JSON. Please use a better evaluation model." The examples enforce JSON with `lm-format-enforcer` or `instructor`. The judge is passed per metric: `AnswerRelevancyMetric(model=custom_llm)`. — [DeepEval custom LLMs guide](https://deepeval.com/guides/guides-using-custom-llms)
- Ollama:
  - CLI: `deepeval set-ollama --model=deepseek-r1:1.5b --base-url="http://localhost:11434"`, plus `--save` and `deepeval unset-ollama`.
  - Python: `OllamaModel(model="deepseek-r1:1.5b", base_url="http://localhost:11434", temperature=0)`.
  - Env route: `LOCAL_MODEL_API_KEY=ollama` and `LOCAL_MODEL_BASE_URL=...` in `.env.local`.

  — [DeepEval Ollama](https://deepeval.com/integrations/models/ollama)
- vLLM or any OpenAI-compatible server:
  - CLI: `deepeval set-local-model --model=<model_name> --base-url="http://localhost:8000/v1/"`.
  - Python: `LocalModel(base_url=..., api_key="vllm", temperature=0)`.
  - Every parameter is optional and falls back to `LOCAL_MODEL_NAME`, `LOCAL_MODEL_BASE_URL` and `LOCAL_MODEL_API_KEY`.

  — [DeepEval vLLM](https://deepeval.com/integrations/models/vllm)
- `LLMTestCase` fields:
  - `input` and `actual_output` (in effect required)
  - `expected_output`
  - `expectations` (`must`, `must_not`, `model`, `eval_mode`)
  - `context` (static, ideal), and `retrieval_context` (what the retriever actually returned at runtime)
  - `tools_called` and `expected_tools`, both `ToolCall(name, description, reasoning, output, type=FUNCTION|MCP, input_parameters)`
  - `expected_labels`
  - `token_cost` and `completion_time` (seconds)
  - `flaky`, which turns a failure into a warning instead of blocking CI
  - `name` and `tags`

  The live pattern is `actual_output=chatbot.run(input)`. Precomputed outputs are also supported. — [DeepEval test cases](https://deepeval.com/docs/evaluation-test-cases)
- Tracing:
  - `@observe(type="llm"|"retriever"|"tool"|"agent", metrics=[...], name=...)` decorates app functions.
  - Inside them, `update_current_span(input=..., output=..., retrieval_context=...)` builds a span-level test case and `update_current_trace(...)` builds the end-to-end one.
  - `type` is a display label and does not change scoring.
  - Type-specific kwargs are `model` and cost per token for llm, `embedder` for retriever, `description` for tool, and `available_tools`/`handoff_agents` for agent.

  — [DeepEval tracing](https://deepeval.com/docs/evaluation-llm-tracing)

### Inferences
- DeepEval's split between the **judge adapter** and **SUT output capture** is worth copying. A reliability tester needs both, configured separately. Users will often want a local judge (Ollama or vLLM) even when the SUT is a remote HTTP app.
- Requiring schema-constrained output from the judge is a real failure point with small local models. A self-hosted tool should support `response_format`/JSON-schema guided decoding (vLLM and llama.cpp support it) and treat parse failures as their own category instead of as low scores.
- The `LLMTestCase` field set (input, actual_output, expected_output, context, retrieval_context, tools_called, latency, cost, flaky) is a sensible canonical row schema for DuckDB.

### Gaps
- The `ConversationalTestCase`/`Turn` shape and how `evals_iterator()` drives the app over goldens were not on the pages I fetched.
- I could not confirm a dedicated LM Studio command. The generic `set-local-model` presumably covers it, but that is an inference.

---

## 3. Ragas: evaluating a RAG app, local LLM/embedding wrappers, testset generation

### Takeaway
Ragas has **no target adapter**. Users run their RAG app themselves, collect `user_input`, `retrieved_contexts`, `response` and `reference` into an `EvaluationDataset`, and call `evaluate()`. The models that need adapters are the judge LLM and the embeddings, configured through `llm_factory`/`embedding_factory` (OpenAI client or LiteLLM) or the LangChain wrappers.

### Cited Findings
- The getting-started flow builds dataset records with keys `user_input`, `retrieved_contexts`, `response` and `reference`, then:
  ```python
  evaluation_dataset = EvaluationDataset.from_list(dataset)
  evaluate(..., metrics=[LLMContextRecall(), Faithfulness(), FactualCorrectness()], llm=evaluator_llm)
  ```
  Sample output: `{'context_recall': 1.0, 'faithfulness': 0.8571, 'factual_correctness': 0.7280}`. The judge is `LangchainLLMWrapper(ChatOpenAI(model="gpt-4o"))`. — [Ragas RAG eval](https://docs.ragas.io/en/stable/getstarted/rag_eval/)
- Custom models:
  - "Ragas provides factory functions (`llm_factory` and `embedding_factory`) that support multiple providers".
  - With an OpenAI client: `llm_factory("gpt-4o", client=OpenAI(api_key=...))`, which works with any OpenAI-compatible base URL by configuring the client.
  - With LiteLLM: `llm_factory(..., provider="litellm", client=litellm.completion)`. The docs note: "Pass litellm.completion (the function), not the module".

  — [Ragas customize models](https://docs.ragas.io/en/stable/howtos/customizations/customize_models/)
- The integrations list covers Bedrock, Haystack, Griptape, LangChain, LlamaIndex (RAG and agents), LlamaStack, OCI Gen AI, R2R and Swarm, plus Arize Phoenix and LangSmith for tracing. — [Ragas integrations](https://docs.ragas.io/en/stable/howtos/integrations/)

### Inferences
- The four-field RAG record (`user_input`, `retrieved_contexts`, `response`, `reference`) is the de facto standard; DeepEval's `retrieval_context` matches it. A tester that wants RAG metrics needs the SUT adapter to return **retrieved contexts alongside the answer**. Concretely, a response-mapping rule such as `contexts: json.sources[*].text` next to `output: json.answer`.
- Ragas mixes two API generations (LangChain wrappers in getting-started, factories in how-tos). It is better used as a metric library than as an integration model.

### Gaps
- I did not fetch the testset generation (`TestsetGenerator`) API or the newer `@experiment` decorator flow, and the docs pages showed no Ragas version.
- I did not verify whether `LangchainLLMWrapper` is formally deprecated.

---

## 4. Inspect AI (UK AISI): model providers, custom ModelAPI, agents/sandboxes, log format

### Takeaway
Inspect uses model strings of the form `provider/model`. Local engines are first-class (`vllm/`, `sglang/`, `hf/`, `ollama/`, `llama-cpp-python/`), and there is a generic `openai-api/<provider>/<model>` for anything OpenAI-compatible. Anything else is plugged in as a `ModelAPI` subclass registered through `@modelapi` and a setuptools entry point. Concurrency is set by `max_connections`, and retry or auth-refresh behaviour by overriding methods on the subclass.

### Cited Findings
- vLLM:
  - `inspect eval arc.py --model vllm/meta-llama/Meta-Llama-3-8B-Instruct` starts a server automatically.
  - To use a running server, set `VLLM_BASE_URL=http://localhost:8080/v1` and `VLLM_API_KEY`. That URL is a single global endpoint.
  - `max_connections` defaults to 32.
  - Rejected requests are retried after 5 s (`-M retry_delay=3` changes this).
  - Local weights: `vllm/local -M model_path=./my-model`.

  — [Inspect providers](https://inspect.aisi.org.uk/providers.html)
- Hugging Face: `hf/<model>`, or `hf/local` with `model_path`/`tokenizer_path`. SGLang: `sglang/<model>` with an optional `SGLANG_BASE_URL`. — [Inspect providers](https://inspect.aisi.org.uk/providers.html)
- Ollama is `ollama/llama3.1`. `OLLAMA_BASE_URL` defaults to `http://localhost:11434/v1`, and the `emulate_tools` model arg emulates tool calling. llama-cpp-python is `llama-cpp-python/llama3`, with `LLAMA_CPP_PYTHON_BASE_URL` defaulting to `http://localhost:8000/v1`. — [Inspect providers](https://inspect.aisi.org.uk/providers.html)
- Generic OpenAI-compatible: `openai-api/<provider>/<model>` reads `<PROVIDER>_API_KEY` and `<PROVIDER>_BASE_URL`, upper-cased with hyphens turned into underscores. Example: `DEEPSEEK_BASE_URL=https://api.deepseek.com` with `--model openai-api/deepseek/deepseek-flash`. — [Inspect providers](https://inspect.aisi.org.uk/providers.html)
- Custom ModelAPI:
  - `__init__(model_name, base_url, api_key, api_key_vars, config: GenerateConfig, **model_args)`, which must call `super().__init__()`.
  - `async generate(input: list[ChatMessage], tools: list[ToolInfo], tool_choice, config) -> ModelOutput`, or optionally `tuple[ModelOutput, ModelCall]`.
  - Registration: `@modelapi(name="custom")` on a function that imports and returns the class, so provider dependencies stay optional.
  - Entry point: `[project.entry-points.inspect_ai] evaltools = "evaltools._registry"`.
  - Overridable methods: `max_connections()`; `connection_key()`, which scopes concurrency per account; `should_retry(ex)`, e.g. `isinstance(ex, RateLimitError)`; and `is_auth_failure(ex)`, which triggers an API-key refresh.

  — [Inspect Model API extensions](https://inspect.aisi.org.uk/extensions-model-api.html)
- Extension types include Model APIs and Sandboxes ("Local or cloud container runtimes for tool execution"), discovered through setuptools entry points. — [Inspect extensions](https://inspect.aisi.org.uk/extensions.html)
- Logs:
  - `.eval` is a binary format about 1/8 the size of `.json`, and the default since v0.3.46. `INSPECT_LOG_FORMAT`/`--log-format` change it.
  - `read_eval_log()` with `header_only`, `read_eval_log_sample(s)()`.
  - `EvalLog` fields include `status`, `eval`, `plan`, `results`, `stats` (token usage), `error`, `samples` and `reductions`.
  - The default dir is `./logs`, changed with `--log-dir` or `INSPECT_LOG_DIR`. `inspect view` updates live.

  — [Inspect eval logs](https://inspect.aisi.org.uk/eval-logs.html)

### Inferences
- `connection_key()` + `max_connections()` + `should_retry()` is a clean, small contract for per-endpoint concurrency and retry policy, and it maps directly onto an asyncio semaphore keyed by target in a FastAPI worker.
- Base URLs from env vars named after the provider work well in a self-hosted deployment, because clients set env and do not edit config files.
- Inspect is model-centric. To test a whole app, users write solvers/agents or a custom ModelAPI that calls the app, so its HTTP-app story is weaker than promptfoo's.

### Gaps
- I did not fetch the agent (ReAct), solver, sandbox (docker/local, `@sandboxenv`) or caching (`cache=`) pages, so their exact APIs are unverified here.
- No Inspect version number was visible on the pages I fetched.

---

## 5. EleutherAI lm-evaluation-harness: model types and task YAML

### Takeaway
lm-eval is a benchmark harness for **models**, not apps. It supports `hf` and `vllm` in-process, and `local-completions`/`local-chat-completions` against OpenAI-compatible HTTP servers. Loglikelihood and MCQ tasks such as MMLU only work on completion endpoints with logprobs, not on chat endpoints.

### Cited Findings
- `lm_eval --model hf --model_args pretrained=EleutherAI/gpt-j-6B --tasks hellaswag --device cuda:0 --batch_size 8`. — [lm-eval README](https://github.com/EleutherAI/lm-evaluation-harness)
- `lm_eval --model vllm --model_args pretrained={model_name},tensor_parallel_size={GPUs_per_model},dtype=auto,gpu_memory_utilization=0.8,data_parallel_size={model_replicas} --tasks lambada_openai --batch_size auto`. — [lm-eval README](https://github.com/EleutherAI/lm-evaluation-harness)
- `lm_eval --model local-completions --tasks gsm8k --model_args model=facebook/opt-125m,base_url=http://{yourip}:8000/v1/completions,num_concurrent=1,max_retries=3,tokenized_requests=False,batch_size=16`. Use `--log_samples --output_path results` to save per-sample logs. — [lm-eval README](https://github.com/EleutherAI/lm-evaluation-harness)
- API args:
  - `num_concurrent` (default 1)
  - `max_retries` (default 3)
  - `tokenized_requests` (default True)
  - `tokenizer_backend` (`tiktoken`/`huggingface`/None), required for loglikelihood and MCQ
  - `--apply_chat_template` for instruct models on completion APIs

  "Currently loglikelihood and MCQ based tasks (such as MMLU) are only supported for completion endpoints." The default header is `Authorization: Bearer <api_key>`. Custom APIs subclass `TemplateAPI` and override `_create_payload`, `parse_generations`, `parse_logprobs`, `header` and `api_key`. — [lm-eval API guide](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/API_guide.md)
- Task YAML fields:
  - `task`
  - `dataset_path` (HF Hub name) and `dataset_name` (`null` if none)
  - `doc_to_text: "{{passage}}\nQuestion: {{question}}?\nAnswer:"`
  - `doc_to_target: label`
  - `metric_list` with `metric`, `aggregation` and `higher_is_better`
  - `output_type`, e.g. `multiple_choice`

  — [lm-eval new task guide](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/new_task_guide.md)
- Version: the README cites v0.4.x (the citation lists v0.4.3, July 2024), and the newest news item is "[2026/09] Plugins". — [lm-eval README](https://github.com/EleutherAI/lm-evaluation-harness)

### Inferences
- For the MVP, lm-eval is a possible **optional backend** for academic benchmarks against a client's vLLM or llama.cpp server (`local-completions`). It does not suit app-level testing.
- The `TemplateAPI` hooks (`_create_payload`/`parse_generations`/`header`) are the Python-class equivalent of promptfoo's HTTP template plus transformResponse, which confirms "request builder + response parser" as the universal pattern.

### Gaps
- The README fetch showed no `local-chat-completions` example command, a full `output_type` list (I believe it is `generate_until`, `loglikelihood`, `loglikelihood_rolling` and `multiple_choice`, but did not verify that on the fetched page), or `generation_kwargs`/`filter_list` syntax.

---

## 6. OpenAI Evals (openai/evals) and the hosted Evals API

### Takeaway
The open-source `openai/evals` repo now points users to the hosted OpenAI Dashboard Evals and does not accept evals with custom code. For a self-hosted tool it is effectively legacy. Its "Completion Function" abstraction, a registry YAML entry naming a Python class plus args, is the historical precedent for pluggable SUTs.

### Cited Findings
- The README opens with "You can now configure and run Evals directly in the OpenAI Dashboard." and says "Please note that we are currently not accepting evals with custom code!" The repo shows 691 commits on main. "For more advanced use cases like prompt chains or tool-using agents, you can use our Completion Function Protocol." — [openai/evals README](https://github.com/openai/evals)
- Registry YAML for a completion function:
  ```yaml
  langchain/llm/flan-t5-xl:
    class: evals.completion_fns.langchain_llm:LangChainLLMCompletionFn
    args:
      llm: HuggingFaceHub
      llm_kwargs:
        repo_id: google/flan-t5-xl
  ```
  Run with `oaieval langchain/llm/flan-t5-xl test-match` or `oaieval my_completion_fn test-match --registry_path ~/my_project`. — [openai/evals completion-fns](https://github.com/openai/evals/blob/main/docs/completion-fns.md)

### Inferences
- The "registry entry = `module:Class` + `args`" pattern is a minimal, familiar way to let clients plug in Python adapters without code changes to the tool.
- The hosted OpenAI Evals API runs in OpenAI's cloud, so it cannot reach systems inside a client network. It is not relevant as an integration model for an on-prem tool.

### Gaps
- I did not fetch the exact `CompletionFn` protocol signature (`completion-fn-protocol.md`), the repo's last commit date, or hosted Evals API docs.

---

## 7. Giskard: v2 vs v3, model wrapping, scan, RAGET

### Takeaway
Giskard v2 (`giskard.Model` wrapping a `predict(df)` function, then `giskard.scan`) is **legacy and unmaintained**. v3 (stable September 2026, 3.0.1 on 2026-10-02) is a rewrite split into `giskard-checks`, `giskard-scan`, `giskard-agents`, `giskard-llm` and `giskard-core`. Its stated goal is one API that can wrap any LLM, agent or pipeline. v2 APIs do not exist in v3.

### Cited Findings
- v2 wrapping:
  ```python
  def model_predict(df: pd.DataFrame): ...
  giskard_model = giskard.Model(
      model=model_predict,
      model_type="text_generation",
      name="Climate Change Question Answering",
      description="This model answers any question about climate change based on IPCC reports",
      feature_names=["question"],
  )
  scan_results = giskard.scan(giskard_model)
  scan_results.to_html("model_scan_results.html")
  ```
  `name` and `description` drive domain-specific probe generation. — [Giskard legacy docs: LLM scan](https://legacy-docs.giskard.ai/en/stable/open_source/scan/scan_llm/index.html)
- A local judge goes through LiteLLM: `giskard.llm.set_llm_model("ollama/qwen2.5", disable_structured_output=True, api_base="http://localhost:11434")` and `giskard.llm.set_embedding_model("ollama/nomic-embed-text", api_base=...)`. The page states "This legacy documentation is no longer updated." — [Giskard legacy docs](https://legacy-docs.giskard.ai/en/stable/open_source/scan/scan_llm/index.html)
- v3 history: announced 2026-02-17 as "an AI system with one clean API that can wrap anything – an LLM, a classifier, a black-box agent, a multi-step pipeline" (Apache 2.0). Beta announced 2026-04-02. "Giskard v3 is here!" on 2026-09-02, requiring Python ≥3.12. — [GitHub discussion #2250](https://github.com/orgs/Giskard-AI/discussions/2250); [Giskard blog](https://www.giskard.ai/knowledge/announcing-giskard-open-source-v3); [GitHub discussion #2814](https://github.com/orgs/Giskard-AI/discussions/2814)
- v3 is split into five packages. giskard-checks uses "scenarios", meaning ordered interactions plus checks: exact and semantic match, groundedness, conformity, JSON validity and custom checks. It also exports JUnit XML. v2 APIs (`giskard.Model`, `Dataset`, `testing`, Hub) are gone; pin with `pip install 'giskard[llm]>2,<3'` to keep them. v2 is "no longer actively maintained". The repo was renamed `giskard-oss`. Hub 3.0 (commercial) "supports any agent that communicates via JSON". — [PyPI giskard](https://pypi.org/project/giskard/) (as summarised by search results; conflicting third-party pages still list v3 as beta)

### Inferences
- The v2 "wrap a `predict(df)->list[str]` function + natural-language name/description" pattern is notable. The SUT description becomes input to adversarial probe generation, which works the same way as promptfoo's `purpose`. A reliability tester should ask for a system description per target.
- Batch-oriented prediction (a DataFrame in, a list out) is a reasonable option for in-process Python adapters, because it allows vectorised or batched calls.

### Gaps
- I did not verify the exact v3 target-wrapping API in giskard-checks.
- I did not verify RAGET (the v2 RAG testset generator) or its v3 replacement in giskard-scan from primary docs. Version and date facts come from search-result summaries of PyPI and the GitHub discussions, not full page fetches.

---

## 8. Other frameworks: Azure AI Evaluation SDK / PromptFlow, Opik, Google ADK, LangChain/LlamaIndex

### Takeaway
The Azure AI Evaluation SDK and Opik both use a **"target/task = Python callable"** model. The callable takes one dataset row and returns a dict. Column-mapping expressions (`${data.x}`, `${outputs.y}`) then route dataset fields and SUT outputs into evaluator parameters.

### Cited Findings
- Azure AI Evaluation SDK (`pip install azure-ai-evaluation`). `evaluate(data="data.jsonl", target=askwiki, evaluators={...}, evaluator_config={"default": {"column_mapping": {"query": "${data.queries}", "context": "${outputs.context}", "response": "${outputs.response}"}}})`. "A target can be any callable class." Data must be JSONL. Output is `{'metrics': {...}, 'rows': [{'inputs.*', 'outputs.*'}], 'traces': {}}`. The page is labelled "Foundry (classic)" (updated 2026-11-30). AI-assisted evaluators expect a GPT-family judge in `model_config`. — [Microsoft Learn: evaluate SDK (classic)](https://learn.microsoft.com/en-us/azure/ai-foundry/how-to/develop/evaluate-sdk)
- Opik: `evaluate(dataset=dataset, task=evaluation_task, scoring_metrics=[hallucination_metric])` with `def evaluation_task(x): return {"output": ...}`. The dict keys must match metric params, or be remapped with `scoring_key_mapping`. `task_threads`/`scoring_threads` control concurrency, `nb_samples` takes a subset, and the `@track` decorator traces nested calls. — [Opik evaluate](https://www.comet.com/docs/opik/evaluation/evaluate_your_llm)

### Inferences
- `${data.*}`/`${outputs.*}` column mapping is a clean, declarative way to connect "what the SUT returned" to "what a metric needs" without code. It is reusable as-is in a FastAPI and DuckDB tool.
- Azure's built-in judges assume Azure/OpenAI GPT models and a cloud project for safety evaluators, so they do not fit an air-gapped deployment.

### Gaps
- Not researched within budget: Google ADK eval (`adk eval`, `.test.json`/evalset format), LangChain/LangSmith evaluators, LlamaIndex evaluators, PromptFlow's own `pf run`/evaluate status, Opik self-hosting and LiteLLM judge configuration.
- I found no fetched source for head-to-head comparisons (promptfoo vs DeepEval vs Inspect).

---

## 9. Cross-cutting: which abstraction covers most real-world integrations, and what users complain about

### Takeaway
Three adapter types cover nearly every case:
1. **OpenAI-compatible chat/completions** for self-hosted models (vLLM, Ollama, llama.cpp, SGLang, LM Studio, LocalAI). Every framework supports it, usually as "OpenAI provider + base_url".
2. A **declarative HTTP template** with a response extractor, sessions, auth and TLS, for in-house apps (RAG, agents, gateways).
3. A **Python callable** `(prompt, options, context) -> {output, ...}`, or a `predict(rows)` batch variant, as the escape hatch, with an `exec`/shell variant for CLIs.

Most user complaints are about response-shape mapping and transform files, not transport.

### Cited Findings
- OpenAI-compatible via base URL is supported everywhere:
  - promptfoo `apiBaseUrl` — [promptfoo vLLM](https://www.promptfoo.dev/docs/providers/vllm/)
  - Inspect `openai-api/<provider>/<model>`, `VLLM_BASE_URL` and `OLLAMA_BASE_URL` — [Inspect providers](https://inspect.aisi.org.uk/providers.html)
  - DeepEval `set-local-model --base-url` — [DeepEval vLLM](https://deepeval.com/integrations/models/vllm)
  - lm-eval `local-completions base_url=` — [lm-eval README](https://github.com/EleutherAI/lm-evaluation-harness)
  - Ragas `llm_factory(client=OpenAI(...))` — [Ragas customize models](https://docs.ragas.io/en/stable/howtos/customizations/customize_models/)
  - Giskard v2 via LiteLLM `api_base` — [Giskard legacy](https://legacy-docs.giskard.ai/en/stable/open_source/scan/scan_llm/index.html)
- Python-callable targets: Azure `target=` — [Microsoft Learn](https://learn.microsoft.com/en-us/azure/ai-foundry/how-to/develop/evaluate-sdk); Opik `task=` — [Opik](https://www.comet.com/docs/opik/evaluation/evaluate_your_llm); promptfoo `call_api` — [promptfoo Python](https://www.promptfoo.dev/docs/providers/python/); Giskard v2 `predict(df)` — [Giskard legacy](https://legacy-docs.giskard.ai/en/stable/open_source/scan/scan_llm/index.html)
- Pain points found in promptfoo GitHub issues and PRs:
  - **Unexpected response shape:** `generate dataset` crashed with `TypeError ... reading 'length'` when a custom HTTP provider's JSON differed from the expected shape. The fix adds an error naming the expected shape, pointing at `transformResponse` and quoting the received snippet. — [Issue #11293](https://github.com/promptfoo/promptfoo/issues/11293), [PR #11302](https://github.com/promptfoo/promptfoo/pull/11302)
  - **Falsy values:** `createTransformResponse` passed `data || null`, so falsy response values were lost. — [PR #11792](https://github.com/promptfoo/promptfoo/pull/11792)
  - **File-based transforms:** a transform file failed to import. — [Issue #3655](https://github.com/promptfoo/promptfoo/issues/3655)
  - **Proxy and HTTPS:** `useHttps: false` was ignored, and an `https_proxy` env var silently broke target requests ("Request was cancelled"). — [Issue #4002](https://github.com/promptfoo/promptfoo/issues/4002)
  - **Target-setup wizard:** generated transforms were not validated (`json.status` accepted at confidence 0.7), and secret headers leaked into the saved config and session response. — [PR #7369](https://github.com/promptfoo/promptfoo/pull/7369)
  - **UI state:** a form reset on paste because of a shallow-copied config, and enabling streaming did not persist `streamResponse`. — [PR #7503](https://github.com/promptfoo/promptfoo/pull/7503)
- Small local judges fail on structured output ("Evaluation LLM outputted an invalid JSON"). — [DeepEval custom LLMs](https://deepeval.com/guides/guides-using-custom-llms). Giskard turns structured output off for Ollama (`disable_structured_output=True`). — [Giskard legacy](https://legacy-docs.giskard.ai/en/stable/open_source/scan/scan_llm/index.html)
- Local red-team attack generation is "generally low" quality, by the vendor's own statement. — [promptfoo red-team config](https://www.promptfoo.dev/docs/red-team/configuration/)

### Inferences
Design patterns for a self-hosted FastAPI + DuckDB reliability tester:
1. **Target types (MVP):** `openai_compatible` (base_url, model, api_key_env, chat|completion), `http` (template, extractor, session, auth, TLS, retry), and `python` (`module:function` with a `(prompt, options, context) -> dict` contract, as in promptfoo and openai/evals). Add `exec` (argv/stdin JSON → stdout) later, because it is cheap. Skip in-process `hf`/`vllm`: clients already run servers.
2. **One normalized response contract:** `output`, `error`, `contexts[]` (for RAG), `tool_calls[]` (`name`, `input_parameters`, `output`, as in DeepEval's ToolCall), `token_usage`, `latency_ms`, `cost`, `session_id`, `raw` (the full response body for debugging), and `metadata`. Store `raw` in DuckDB, because shape mismatches are the top complaint.
3. **Mapping:** prefer JSONPath/JMESPath (or `${outputs.x}` style column mapping, as in Azure) over executing user JS or Python strings. This avoids a code-execution trust boundary in the server. A "test connection" button should show the raw response next to the extracted fields and fail loudly with expected vs received shape (the lesson of promptfoo #11293).
4. **Operational knobs per target:**
   - `max_concurrency`, a semaphore keyed per target or credential (Inspect's `connection_key`)
   - `retry_on` [429, 5xx], `max_retries` and exponential backoff
   - `timeout_ms`
   - `validate_status`
   - `delay_ms` (any value above 0 implies concurrency 1, as in promptfoo red team)
   - honour or explicitly disable proxy env vars, given the promptfoo #4002 lesson
5. **Secrets:** reference env vars or a secrets store, never persist resolved headers in run configs or results (the promptfoo #7369 lesson).
6. **Separate judge config from SUT config** (DeepEval/Ragas/Giskard). Default the judge to a local OpenAI-compatible endpoint, with JSON-schema guided decoding and graceful parse-failure handling.
7. **Ask for `purpose`/`description` per target** (promptfoo `purpose`, Giskard `name`/`description`) to steer generated probes.
8. **Raw-request paste** (promptfoo `request: |`) is a strong UX shortcut for in-house HTTP systems.

### Gaps
- I did not search DeepEval, Ragas or Inspect GitHub issues for pain points within the budget, so the complaint evidence is promptfoo-heavy.
- I found no quantitative data on which adapter type users choose most often. The "three adapters cover most cases" conclusion is inferred from what all frameworks converge on, not measured.
