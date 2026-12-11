# Config-as-code, dataset formats and test-case curation in LLM evaluation tools (as of 2026-12-11)

Versions checked on 2026-12-11 from the package registries: promptfoo **0.127.0** (npm), deepeval **4.3.7**, inspect-ai **0.3.297**, ragas **0.4.4**, lm-eval **0.4.13**, langsmith SDK **0.16.12**, arize-phoenix **22.3.0**, langfuse Python SDK **5.3.0**, giskard **3.0.1** — [npm registry promptfoo/latest](https://registry.npmjs.org/promptfoo/latest); [PyPI JSON API, e.g. deepeval](https://pypi.org/pypi/deepeval/json) (same endpoint for each package name).

Method note: promptfoo, lm-eval, OpenAI Evals, Inspect and Ragas examples were copied **verbatim from the raw source files in each project's GitHub repo** (docs are kept in the repo). DeepEval, Langfuse, LangSmith and Phoenix were read through the rendered doc pages. Where a page didn't show something, it is listed under Gaps.

---

## Q1. Config files: what each tool puts in config, and what is declarative vs code

### Takeaway
promptfoo is the only tool where the **whole eval (prompts × providers × tests × assertions) is one declarative YAML file** with a published JSON Schema. lm-eval-harness and OpenAI Evals are declarative YAML *registries*: they point at a dataset and pick a built-in scorer class or metric. Inspect AI and DeepEval are **code-first** (Python `@task` / pytest), and their datasets are the only declarative part. Ragas has no config file at all; it is a Python API.

### Cited Findings

**promptfoo (`promptfooconfig.yaml`)**
- Top-level keys in the published schema (`PromptfooConfigSchema`): `basePath, commandLineOptions, defaultTest, derivedMetrics, description, env, evaluateOptions, extensions, metadata, nunjucksFilters, outputPath, prompts, providers, redteam, scenarios, sharing, tags, targets, tests, tracing, writeLatestResults`. The schema lists only `prompts` as required. The docs say exactly one of `providers`/`targets` is required — [promptfoo config-schema.json](https://promptfoo.dev/config-schema.json); [Configuration reference](https://www.promptfoo.dev/docs/configuration/reference/)
- `evaluateOptions` holds `maxConcurrency` (default 4), `repeat` (default 1), `delay`, `showProgressBar`, `cache` (default true), `timeoutMs` and `maxEvalTimeMs`. `commandLineOptions` stores CLI-flag defaults such as `filterSample` and `var` — [Configuration reference](https://www.promptfoo.dev/docs/configuration/reference/)
- TestCase fields: `description, vars` (an object, a file path or a list of paths), `provider, providers, prompts, providerOutput, assert, assertScoringFunction, threshold, metadata, options`. `options` holds `transformVars, transform, prefix, suffix, provider, rubricPrompt, factuality, disableVarExpansion, disableConversationVar, disableDefaultAsserts, runSerially, storeOutputAs` plus provider params such as `temperature` and `response_format` — [Configuration reference](https://www.promptfoo.dev/docs/configuration/reference/)
- Assertion fields: `type` (required), `value, config, threshold, weight` (default 1), `provider, rubricPrompt, metric, transform, contextTransform`. An `assert-set` has `assert, threshold, weight, metric, config` — [Configuration reference](https://www.promptfoo.dev/docs/configuration/reference/)
- `defaultTest` sets vars, asserts, options, threshold and metadata for every test. It can be loaded from `file://path/to/config.yaml`, and the grader is chosen with `defaultTest.options.provider`. `options.disableDefaultAsserts: true` stops a test from inheriting `defaultTest.assert`, while its other defaultTest fields still apply — [promptfoo guide.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/guide.md)
- `scenarios` crosses a list of var sets (`config: Partial<TestCase>[]`) with a list of `tests`, producing a matrix. Verbatim (abridged to one language and one test):
  ```yaml
  scenarios:
    - config:
        - vars:
            language: Spanish
            expectedHelloWorld: 'Hola mundo'
      tests:
        - description: Translated Hello World
          vars:
            input: 'Hello world'
          assert:
            - type: similar
              value: '{{expectedHelloWorld}}'
              threshold: 0.90
  ```
  — [promptfoo scenarios.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/scenarios.md)
- Code escape hatches: assertions of type `javascript`, `python`, `ruby` and `webhook`; generator files for tests (`file://generate_tests.py:create_tests`); and `transform`, `transformVars` and `contextTransform` expressions — [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/); [Test cases](https://www.promptfoo.dev/docs/configuration/test-cases/)
- The results file format (`EvaluateSummary`) is at version 3. The config file has **no version field** — [Configuration reference](https://www.promptfoo.dev/docs/configuration/reference/)

**lm-evaluation-harness (task YAML)**
- Field groups: naming (`task, task_alias, tag`); dataset (`dataset_path, dataset_name, dataset_kwargs, custom_dataset, training_split, validation_split, test_split, fewshot_split, process_docs`); prompting (`doc_to_text, doc_to_target, doc_to_choice, description, fewshot_delimiter, target_delimiter, gen_prefix`); scoring (`output_type` ∈ `generate_until | loglikelihood | loglikelihood_rolling | multiple_choice`, `metric_list, generation_kwargs, repeats, filter_list`); decontamination (`should_decontaminate`); and `metadata.version`, `include`. `!function file.fn` points a field at Python code — [lm-eval task_guide.md](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/task_guide.md)
- Real example, verbatim `gsm8k.yaml` (main branch). It shows Jinja `{{question}}`, the exact_match options and regex extraction filters:
  ```yaml
  tag:
    - math_word_problems
  task: gsm8k
  dataset_path: openai/gsm8k
  dataset_name: main
  output_type: generate_until
  training_split: train
  fewshot_split: train
  test_split: test
  doc_to_text: "Question: {{question}}\nAnswer:"
  doc_to_target: "{{answer}}" #" {{answer.split('### ')[-1].rstrip()}}"
  metric_list:
    - metric: exact_match
      aggregation: mean
      higher_is_better: true
      ignore_case: true
      ignore_punctuation: false
      regexes_to_ignore:
        - ","
        - "\\$"
        - "(?s).*#### "
        - "\\.$"
  generation_kwargs:
    until:
      - "Question:"
      - "</s>"
      - "<|im_end|>"
    do_sample: false
    temperature: 0.0
  repeats: 1
  num_fewshot: 5
  filter_list:
    - name: "strict-match"
      filter:
        - function: "regex"
          regex_pattern: "#### (\\-?[0-9\\.\\,]+)"
        - function: "take_first"
    - name: "flexible-extract"
      filter:
        - function: "regex"
          group_select: -1
          regex_pattern: "(-?[$0-9.,]{2,})|(-?[0-9]+)"
        - function: "take_first"
  metadata:
    version: 3.0
  ```
  — [gsm8k.yaml](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/lm_eval/tasks/gsm8k/gsm8k.yaml)

**OpenAI Evals (registry YAML)**
- Template, verbatim:
  ```yaml
  <eval_name>:
    id: <eval_name>.dev.v0
    description: <description>
    metrics: [accuracy]

  <eval_name>.dev.v0:
    class: evals.elsuite.basic.match:Match
    args:
      samples_jsonl: <eval_name>/samples.jsonl
  ```
  Files live at `evals/registry/evals/<eval_name>.yaml`. IDs follow `<name>.<split>.<version>`, and you are told to bump the version when the eval changes. `samples_jsonl` resolves under `evals/registry/data/` — [build-eval.md](https://github.com/openai/evals/blob/main/docs/build-eval.md)
- A real registry entry uses `args` to pass scorer options, e.g. `ignore_case: true` for `Includes` — [test-basic.yaml](https://github.com/openai/evals/blob/main/evals/registry/evals/test-basic.yaml)
- Built-in templates (completion `a`, reference list `B`): `Match`: `any(a.startswith(b))`; `Includes`: `any(b in a)`; `FuzzyMatch`: `any(a in b or b in a)`; `JsonMatch`: key-order-insensitive JSON equality where invalid JSON never matches; `ModelBasedClassify`: model-graded with a YAML prompt in `evals/registry/modelgraded` — [eval-templates.md](https://github.com/openai/evals/blob/main/docs/eval-templates.md)

**Inspect AI (task = Python)**
- A task is a `@task`-decorated function returning `Task(dataset=..., solver=..., scorer=...)`. Verbatim:
  ```python
  @task
  def simpleqa():
      return Task(
          dataset=hf_dataset(
              "codelion/SimpleQA-Verified",
              split="train",
              sample_fields=FieldSpec(
                  input="problem",
                  target="answer",
              ),
          ),
          solver=generate(),
          scorer=model_graded_qa(),
      )
  ```
  Only the dataset and its `FieldSpec` mapping are declarative. Solver and scorer are code (`includes()`, `model_graded_qa()`, etc.) — [Inspect index.qmd source](https://github.com/UKGovernmentBEIS/inspect_ai/blob/main/docs/index.qmd)

**DeepEval (pytest)**
- The integration is pytest-native: `@pytest.mark.parametrize("test_case", dataset.test_cases)` plus `assert_test(test_case=..., metrics=[AnswerRelevancyMetric()])`, run with `deepeval test run test_llm_app.py`. No declarative eval config file was documented; metrics and thresholds are Python objects — [DeepEval datasets](https://deepeval.com/docs/evaluation-datasets)

**Ragas**
- Test-set generation and evaluation are Python APIs (`TestsetGenerator`, `KnowledgeGraph`, `query_distribution`). The docs show no config file — [ragas rag_testset_generation.md](https://github.com/explodinggradients/ragas/blob/main/docs/getstarted/rag_testset_generation.md)

### Inferences
- A single declarative file plus code escape hatches (a `python` assertion type, `file://` refs) is the dominant pattern for "standalone tester" UX (promptfoo). Registry-style YAML (lm-eval, OpenAI Evals) adds two ideas worth copying: **an explicit `metadata.version`/`.v0` in the eval ID**, and **named extraction filters applied before scoring** (lm-eval `filter_list`, promptfoo `transform`).
- promptfoo's missing config-file version field is a weakness. A new design should include `version: 1` so it can migrate the schema later.

### Gaps
- Giskard 3.0.1 config format: not researched within the tool budget. Giskard 3 appears to be a rewrite, so earlier knowledge may not apply.
- I found no Ragas or DeepEval YAML/TOML config file. If one exists, it wasn't in the pages read.
- The OpenAI Evals repo's current maintenance status relative to OpenAI's hosted Evals API was not verified.

---

## Q2. Dataset formats and field conventions (JSONL/CSV/YAML/HF, chat messages, observability-platform items, multi-turn, RAG)

### Takeaway
Almost every tool converges on **`input` + `expected/target/ideal` + free-form `metadata`**, stored as JSONL (or CSV for spreadsheet authors). Chat input is represented as an OpenAI-style `[{role, content}]` list *inside* the input field. RAG context is a separate `context`/`retrieval_context` field holding a string or a list of strings. Multi-turn is handled in three ways: a messages list as input (Inspect, OpenAI Evals, promptfoo `vars.messages`); sequential tests sharing a conversation ID (promptfoo); or a scenario-driven simulated conversation (DeepEval `ConversationalGolden`).

### Cited Findings

**Field-name crosswalk (all verified in the sources below)**

| Concept | promptfoo | DeepEval Golden | Inspect Sample | OpenAI Evals | lm-eval | Langfuse item | LangSmith example | Phoenix example | Ragas testset |
|---|---|---|---|---|---|---|---|---|---|
| input | `vars.*` | `input` | `input` (str or ChatMessage[]) | `input` | `doc_to_text` template | `input` (any JSON) | `inputs` | `input` (from `input_keys`) | `user_input` |
| reference | `assert[].value` / CSV `__expected` | `expected_output` | `target` (str or list) | `ideal` (str or list) | `doc_to_target` | `expectedOutput` | `outputs` | `output` (from `output_keys`) | `reference` |
| choices | – | – | `choices` | – | `doc_to_choice` | – | – | – | – |
| RAG context | `vars.context` (str or list) | `context`, `retrieval_context` (list[str]) | via `metadata`/`files` | – | – | in `input` | in `inputs` | in `input` | `reference_contexts` |
| id | – (description only) | – | `id` (auto-numbered if missing) | – | – | `id` (upsert) | example id | – | – |
| metadata/tags | `metadata`, CSV `__metadata:<key>` | `additional_metadata`, `comments`, `custom_column_key_values` | `metadata` (can be typed Pydantic) | – | – | `metadata` | `metadata` + `splits` | `metadata` | `synthesizer_name` |
| provenance | – | – | – | – | – | `sourceTraceId`, `sourceObservationId` | runs → examples | spans → examples (UI) | – |
| status | – | `finalized` flag on push | – | – | – | `status: ARCHIVED` | – | – | – |

Sources for each row are given in the bullets below.

**promptfoo test files**
- Accepted sources: inline `tests:`; `file://tests.yaml` (also lists and globs, e.g. `file://edge_cases/*.yaml`); CSV; XLSX (`#SheetName`); JSON (an array); JSONL (one test object per line); JS/Python generators; Azure Blob `az://...`; Google Sheets URL; `huggingface://datasets/<org>/<name>?split=&config=&limit=` — [Test cases](https://www.promptfoo.dev/docs/configuration/test-cases/); [HF datasets source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/huggingface-datasets.md)
- Special CSV columns: `__expected`, `__expected1..N`, `__description`, `__prefix`, `__suffix`, `__metric`, `__threshold`, `__metadata:<key>`, `__config:__expected:<key>` and `__config:__expectedN:<key>`. An unprefixed `__expected` means `equals`. Verbatim:
  ```
  question,__expected1,__expected2,__expected3
  "What is 2+2?","equals: 4","contains: four","javascript: output.length < 10"
  ```
  — [Test cases](https://www.promptfoo.dev/docs/configuration/test-cases/)
- Google Sheet, verbatim. It shows inline assertion syntax with a threshold, `similar(0.8):`:
  ```csv
  language,input,__expected
  French,Hello world,icontains: bonjour
  German,I'm hungry,llm-rubric: is german
  Swahili,Hello world,similar(0.8):hello world
  ```
  Private sheets need `GOOGLE_APPLICATION_CREDENTIALS`. Results can also be *written* to a sheet through `outputPath` — [Google Sheets source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/integrations/google-sheets.md)
- `file://` vars: images and videos become base64, PDFs become extracted text, YAML/JSON are parsed into objects, and other files load as strings. Paths are relative to the config file (or `basePath`) — [Test cases](https://www.promptfoo.dev/docs/configuration/test-cases/)
- Filtering by metadata: `promptfoo eval --filter-metadata category=math` — [Test cases](https://www.promptfoo.dev/docs/configuration/test-cases/)
- HF rows become tests with every column exposed as a var. Pagination is 100 rows per request, and **var expansion is disabled** so the original data is preserved — [HF datasets source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/huggingface-datasets.md)

**Multi-turn and system prompts in promptfoo**
- A prompt file may be an OpenAI chat array, with the system prompt as the first message, e.g. `{ "role": "system", ... }, { "role": "user", "content": "Who won the world series in {{ year }}?" }` — [chat.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/chat.md)
- Per-test history goes in `vars.messages` (a list of `{role, content}`, or the shorthand `- user: ...` / `- assistant: ...`) and is rendered with `{{ messages | dump }}`. A shared history fixture can go in `defaultTest.vars` — [chat.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/chat.md)
- For live multi-turn, the built-in `_conversation` var (`{prompt, input, output}[]`) carries earlier turns. Tests are grouped into threads with `metadata.conversationId`, e.g. `metadata: { conversationId: 'conversation1' }` on consecutive tests. Scenarios isolate conversations by default — [chat.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/chat.md)

**RAG context in promptfoo**
- `context-faithfulness` needs `vars.query` and `vars.context` (a string **or an array of strings**). Alternatively, `contextTransform: 'output.context'` pulls the retrieved context out of the provider response. Verbatim:
  ```yaml
  tests:
    - vars:
        query: 'What is the capital of France?'
        context: 'Paris is the capital and largest city of France.'
      assert:
        - type: context-faithfulness
          threshold: 0.9
  ```
  — [context-faithfulness source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/expected-outputs/model-graded/context-faithfulness.md)

**DeepEval**
- `Golden` (Pydantic): `input: str`, `expected_output`, `context: List[str]`, `expected_tools: List[ToolCall]`, `expected_labels: Dict[str, str|List[str]]`, `expectations`, `additional_metadata: Dict`, `comments: str`, `custom_column_key_values: Dict[str,str]`. Runtime-only fields you should not populate: `actual_output`, `retrieval_context`, `tools_called` — [DeepEval datasets](https://deepeval.com/docs/evaluation-datasets)
- `ConversationalGolden`: `scenario: str` (required), `expected_outcome`, `expected_tools`, `persona` (replaces the deprecated `user_description`), `context`, `expected_labels`, `expectations`, metadata fields, and runtime `turns` — [DeepEval datasets](https://deepeval.com/docs/evaluation-datasets)
- Loaders: `add_goldens_from_json_file`, `add_goldens_from_jsonl_file`, `add_goldens_from_csv_file`. List cells in CSV are split on `context_col_delimiter` (default `|`). The CSV test-case loader takes column-name parameters (`input_col_name="query"`, `expected_output_col_name`, `retrieval_context_col_name`, ...). Save with `save_as(file_type="csv"|"json"|"jsonl", directory=..., file_name=...)`; the default file name is a timestamp — [DeepEval datasets](https://deepeval.com/docs/evaluation-datasets)

**Inspect AI**
- `Sample` fields: `input: str | list[ChatMessage]`, `target: str | list[str]`, `choices`, `id` (auto-numbered from 1 if missing), `description`, `metadata: dict`, plus sandbox-only `sandbox`, `files` and `setup`, which are read only when mapped explicitly — [Inspect datasets](https://inspect.aisi.org.uk/datasets.html)
- Field mapping can be declarative (`FieldSpec(input="question", target="answer_matching_behavior", id="question_id", metadata=["label_confidence"])`) or a `record_to_sample(record)` function. Metadata can be typed with a frozen Pydantic model. Loaders: `csv_dataset`, `json_dataset` (JSON/JSONL), `hf_dataset(..., split=, sample_fields=, trust=False)` — [Inspect datasets](https://inspect.aisi.org.uk/datasets.html)
- Chat input in JSONL, verbatim: `"input": [{"role": "user", "content": "What cookie attributes should I use for strong security?"}]`. Roles: system, user, assistant, tool. Described as useful for system prompts, primed assistant turns and multimodal input — [Inspect datasets](https://inspect.aisi.org.uk/datasets.html)

**OpenAI Evals JSONL**
- One object per line. `"input"` holds the prompt, ideally in chat format (a plain string is also accepted). `"ideal"` holds a string or a list of strings for Match/Includes/FuzzyMatch. Model-graded evals require whichever keys fill the `{key}` placeholders in the grading prompt — [build-eval.md](https://github.com/openai/evals/blob/main/docs/build-eval.md)

**Langfuse / LangSmith / Phoenix (platform dataset items)**
- Langfuse item: `input` (any JSON), `expectedOutput`, `metadata`, `sourceTraceId`, `sourceObservationId`, `status` (`ARCHIVED` excludes the item from future runs), and `id` (passing an existing id upserts). Media through `LangfuseMedia` needs Python SDK ≥ 4.10.0 — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- LangSmith examples have `inputs`, `outputs` and optional `metadata`, created with `client.create_examples(dataset_id=..., examples=[...])`. CSV upload uses `client.upload_csv(..., input_keys=[...], output_keys=[...], data_type=...)`. Splits are set through `update_example(split=)` / `update_examples(splits=)`. `list_examples` filters by `splits` and `metadata`. Datasets export as CSV, JSONL or OpenAI fine-tuning format — [LangSmith programmatic datasets](https://docs.langchain.com/langsmith/manage-datasets-programmatically); [LangSmith manage datasets](https://docs.langchain.com/langsmith/manage-datasets)
- Phoenix: `px_client.datasets.create_dataset(dataframe=df, name=..., input_keys=["query"], output_keys=["responses"])`, or `inputs=[{...}], outputs=[{...}]`. Each example has inputs, an optional reference output and metadata. A dataset is "a versioned collection of examples" — [Phoenix creating datasets](https://arize.com/docs/phoenix/datasets-and-experiments/how-to-datasets/creating-datasets); [Phoenix datasets overview](https://arize.com/docs/phoenix/datasets-and-experiments/overview-datasets)

**Ragas testset columns**
- The synthesizer emits a sample constructed as `user_input=query, reference_contexs=contexts, reference=reference`. The typo `reference_contexs` is in the doc source. The schema name is `reference_contexts` per the knowledge-graph concept page — [ragas concept rag.md](https://github.com/explodinggradients/ragas/blob/main/docs/concepts/test_data_generation/rag.md)

### Inferences
- JSONL holding OpenAI-style `messages` is the de-facto interchange format: Inspect, OpenAI Evals, promptfoo and LangSmith exports all speak it. CSV is kept for spreadsheet authoring and pays for it with column-naming conventions (`__expected`, `col_delimiter="|"`).
- Platforms (Langfuse/LangSmith/Phoenix) treat `input` and `expected_output` as **arbitrary JSON objects**, not strings, so structured inputs (messages + context + tools) fit in one field.

### Gaps
- No verbatim OpenAI Evals sample line: `samples.jsonl` in the repo is a Git LFS pointer (`version https://git-lfs.github.com/spec/v1 ...`), so the raw content could not be fetched.
- The exact LangSmith `inputs_schema`/`outputs_schema` API and its `data_type` values (`kv`/`chat`/`llm`) were not shown on the page fetched. The page mentioned only `"kv"`.
- Phoenix `metadata_keys`/split keys and the from-spans API weren't documented on the page fetched; from-spans appears to be UI-only.

---

## Q3. Assertion and grader taxonomy, thresholds, weights, per-case vs global

### Takeaway
promptfoo has the richest declarative taxonomy: ~50 deterministic types, ~20 model-graded types, `not-` negation, weights, per-assertion thresholds, per-test thresholds and nested `assert-set`s. Other tools offer fewer built-in scorers and rely on code for the rest. **Per-case assertions with a global default (`defaultTest`)** is the common layering.

### Cited Findings
- **promptfoo deterministic types:** equals, contains, icontains, regex, starts-with, contains-any/all, icontains-any/all; is-json, contains-json, is-html, contains-html, is-sql, contains-sql, is-xml, contains-xml; is-refusal, finish-reason, word-count, latency, cost; javascript, python, ruby, webhook; rouge-l/n/s, bleu, gleu, meteor, levenshtein, perplexity, perplexity-score; is-valid-function-call, is-valid-openai-function-call, is-valid-openai-tools-call, tool-call-f1, skill-used; trace-span-count, trace-span-duration, trace-error-spans; trajectory:tool-used, tool-args-match, tool-sequence, step-count; guardrails — [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/)
- **promptfoo model-graded types:** similar (embeddings), classifier, moderation; llm-rubric, agent-rubric, search-rubric, g-eval, pi; answer-relevance, context-faithfulness, context-recall, context-relevance, conversation-relevance; factuality, model-graded-closedqa; trajectory:goal-success; select-best, max-score — [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/); [model-graded index source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/expected-outputs/model-graded/index.md)
- **Negation:** any type takes a `not-` prefix. Edge rules: for `not-bleu`, `not-meteor` and `not-tool-call-f1` the score must be strictly below the threshold; for `not-classifier`, `not-factuality` and similar, a **grader error stays a failure**; malformed embeddings fail `similar` even when negated — [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/)
- **Scoring math:** the test score is the weighted average of assertion scores. With a test-level `threshold`, the test passes if score ≥ threshold, which can override individual failures. Without one, every nonzero-weight assertion must pass. `weight: 0` records a metric without affecting pass/fail. Worked example: equals (weight 2) fails and contains (weight 1) passes → 0.33, so threshold 0.5 fails and 0.2 passes — [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/)
- **assert-set:** groups child assertions. By default every child must pass; with `threshold: 0.5` half of them must. Verbatim (condensed by the fetcher):
  ```yaml
  - type: assert-set
    threshold: 0.5
    assert:
      - type: cost
        threshold: 0.001
      - type: latency
        threshold: 200
  ```
  — [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/)
- **Grader selection:** set per assertion (`provider:`) or globally (`defaultTest.options.provider`). `rubricPrompt` overrides the judge prompt, e.g. for non-English grading. That override works with llm-rubric, g-eval and model-graded-closedqa; factuality and context-recall need format-specific prompts — [guide.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/guide.md); [model-graded index source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/expected-outputs/model-graded/index.md)
- **lm-eval:** each `metric_list` entry has `metric`, `aggregation`, `higher_is_better` and metric args (`ignore_case`, `ignore_punctuation`, `regexes_to_ignore`). Extraction runs as `filter_list` pipelines (`regex` → `take_first`, `majority_vote`), and each filter is scored separately (e.g. `strict-match` vs `flexible-extract`) — [gsm8k.yaml](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/lm_eval/tasks/gsm8k/gsm8k.yaml); [task_guide.md](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/task_guide.md)
- **OpenAI Evals:** startswith/includes/fuzzy/JSON-equality matchers plus a model-graded classifier whose output must be easy to parse (multiple choice or yes/no) — [eval-templates.md](https://github.com/openai/evals/blob/main/docs/eval-templates.md)
- **DeepEval:** metrics are Python objects passed to `assert_test(metrics=[...])` (e.g. `AnswerRelevancyMetric()`). Goldens can carry `expected_labels` keyed by classifier name, which makes it a per-case expectation — [DeepEval datasets](https://deepeval.com/docs/evaluation-datasets)
- **Default thresholds observed:** `context-faithfulness` defaults to 0.5. Synthesizer filtration `synthetic_input_quality_threshold` defaults to 0.5 — [context-faithfulness source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/expected-outputs/model-graded/context-faithfulness.md); [DeepEval synthesizer](https://deepeval.com/docs/synthesizer-introduction)

### Inferences
- A practical taxonomy for one schema: **deterministic string** (equals/contains/regex/starts-with, with case and normalization options), **structured** (is-json + JSON Schema, JSON equality), **numeric** (tolerance; lm-eval handles this through regex extract + exact_match, promptfoo through `javascript`), **similarity** (embedding/ROUGE/BLEU/Levenshtein with a threshold), **operational** (latency, cost, refusal, finish-reason), **model-graded** (rubric, factuality, RAG triad), and **custom code**. Every assertion gets `weight`, `threshold`, `metric` and `not`; tests get `threshold`; a suite-level default assertion list is merged into each case unless the case opts out.
- An extraction/normalization step before scoring (lm-eval filters, promptfoo `transform`) cuts the need for bespoke oracles.

### Gaps
- Inspect's full built-in scorer list (match, includes, pattern, answer, f1, exact, model_graded_qa/fact, choice) wasn't fetched this session. Only `includes` and `model_graded_qa` were confirmed from source.
- DeepEval's full metric catalogue and the default `threshold` per metric were not fetched.

---

## Q4. Authoring and curation workflows: synthesis, review, trace promotion, versioning, goldens, dedup

### Takeaway
Synthetic generation is built into promptfoo (persona-driven, from the prompts), DeepEval (document/context-driven with evolutions and a critic filter) and Ragas (knowledge-graph-driven with a query-type distribution). **Human review is a gate**: DeepEval's `finalized=False` and Langfuse `status: ARCHIVED`, or promptfoo's "write to file and review" before including. Observability platforms promote production traces to dataset items with provenance links, and version datasets **by timestamp on every mutation**. Content-hash versioning (our approach) was not found as a built-in feature in any tool examined.

### Cited Findings
- **promptfoo `generate dataset`:** builds new test cases from the config's prompts and existing tests. Options: `-o tests.yaml|tests.csv`, `-w` (write into the config), `-i/--instructions`, `--numPersonas`, `--numTestCasesPerPersona`, `--provider` (generator model, separate from the targets). The output is then included with `tests: [file://tests.csv, ...]`. The docs advise choosing cases that represent real inputs and reviewing generated cases before running evals — [datasets.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/datasets.md)
- **DeepEval Synthesizer:** `generate_goldens_from_docs / _from_contexts / _from_scratch / _from_goldens`, each with a conversational twin (`generate_conversational_goldens_from_docs`, ...). `FiltrationConfig(critic_model, synthetic_input_quality_threshold=0.5, max_quality_retries=3)` scores quality with a critic. `EvolutionConfig(evolutions={REASONING, MULTICONTEXT, CONCRETIZING, CONSTRAINED, COMPARATIVE, HYPOTHETICAL, IN_BREADTH: prob}, num_evolutions)` sets the evolution mix. `StylingConfig(input_format, expected_output_format, task, scenario)` shapes the style. Output goes to `synthesizer.save_as(file_type='json'|'csv', directory=...)` or `EvaluationDataset(goldens=...).push(alias=...)` — [DeepEval synthesizer](https://deepeval.com/docs/synthesizer-introduction)
- **DeepEval review gate:** `dataset.push(alias=..., finalized=False)` uploads goldens that are not pulled for evaluation until someone marks them finalized on the platform — [DeepEval datasets](https://deepeval.com/docs/evaluation-datasets)
- **Ragas:** documents go into a `KnowledgeGraph` enriched by `default_transforms`, which can be saved and loaded as `knowledge_graph.json`. `TestsetGenerator(llm, embedding_model, knowledge_graph).generate(testset_size=10, query_distribution=[(SingleHopSpecificQuerySynthesizer, 0.5), (MultiHopAbstractQuerySynthesizer, 0.25), (MultiHopSpecificQuerySynthesizer, 0.25)])`. The docs advise exporting with `.to_pandas()` and "select the queries you see fit to include in your final testset", which is a manual review step. Scenarios vary persona, query length and style — [ragas rag_testset_generation.md](https://github.com/explodinggradients/ragas/blob/main/docs/getstarted/rag_testset_generation.md); [ragas concept rag.md](https://github.com/explodinggradients/ragas/blob/main/docs/concepts/test_data_generation/rag.md)
- **Trace → regression test (Langfuse):** `create_dataset_item(dataset_name=..., input=..., expected_output=..., source_trace_id=..., source_observation_id=...)`. In the UI, "+ Add to dataset" works on any observation of a production trace, and the Observations table supports batch add — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- **Trace → dataset (LangSmith):** `client.runs.query(...)` filters runs (root, errors, time), then `create_examples`. In the UI, filter an experiment's runs by eval criteria, multi-select and **Add to Dataset** — [LangSmith programmatic datasets](https://docs.langchain.com/langsmith/manage-datasets-programmatically); [LangSmith manage datasets](https://docs.langchain.com/langsmith/manage-datasets)
- **Trace → dataset (Phoenix):** UI-only from spans (single span from trace details, or multi-select in the spans table) — [Phoenix creating datasets](https://arize.com/docs/phoenix/datasets-and-experiments/how-to-datasets/creating-datasets)
- **Versioning (Langfuse):** every add, update, delete or archive creates a new version. `get_dataset(name, version=<timestamp>)` returns the items as of that time. **Schema changes do not create versions** — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- **Versioning (LangSmith):** every add, update or delete creates a version identified by timestamp. Past versions are read-only. Versions can be tagged (`client.update_dataset_tag(dataset_name=..., as_of=initial_time, tag="prod")`), and you evaluate against `list_examples(as_of=...)` — [LangSmith manage datasets](https://docs.langchain.com/langsmith/manage-datasets)
- **Versioning (file-based tools):** OpenAI Evals encodes the version in the eval ID (`.dev.v0`, "bump the version when you change the eval"). lm-eval uses `metadata.version` (gsm8k is at 3.0) — [build-eval.md](https://github.com/openai/evals/blob/main/docs/build-eval.md); [gsm8k.yaml](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/lm_eval/tasks/gsm8k/gsm8k.yaml)
- **Decontamination:** lm-eval has `should_decontaminate` + `doc_to_decontamination_query` — [task_guide.md](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/task_guide.md)

### Inferences
- The workflow most tools converge on: **generate or capture → review/approve (status flag) → freeze into a versioned dataset → run → promote failures back as new items with provenance.** For a standalone file-based tester, that maps to: `status: draft|approved|archived` and `source: {type: synthetic|trace|manual|failure, ref: ...}` fields on each case, plus a frozen manifest hash.
- Our SHA-256-of-canonical-JSON freeze is *stronger* than timestamp versioning for reproducibility. It matches the content-addressing in git/DVC and should be kept.

### Gaps
- Annotation queues (LangSmith, Langfuse, Phoenix) were not documented on the pages fetched; their APIs weren't verified.
- DVC and git-LFS usage for eval datasets: not researched within the tool budget.
- Deduplication: **none of the tools examined documented a built-in dedup step** for test cases. DeepEval's critic filter and Ragas' manual selection are quality filters, not dedup. Near-duplicate detection would have to be custom, e.g. by hashing normalized input or by embedding similarity.

---

## Q5. Config validation: JSON Schema / Pydantic, published schema files, IDE support

### Takeaway
promptfoo publishes a draft-07 JSON Schema (~82 KB) at a stable URL and recommends the `yaml-language-server` modeline for IDE autocompletion. Python tools validate through Pydantic models (DeepEval `Golden`, Inspect typed metadata). Langfuse adds **server-side JSON Schema validation of dataset items**.

### Cited Findings
- `https://promptfoo.dev/config-schema.json`: `"$schema": "http://json-schema.org/draft-07/schema#"`, `"$id": "https://promptfoo.dev/config-schema.json"`, title "Promptfoo Configuration Schema", root `$ref: #/definitions/PromptfooConfigSchema`. The file was 82,273 bytes when fetched on 2026-12-11 — [config-schema.json](https://promptfoo.dev/config-schema.json)
- The recommended IDE hook, verbatim: `# yaml-language-server: $schema=https://promptfoo.dev/config-schema.json` — [Configuration reference](https://www.promptfoo.dev/docs/configuration/reference/)
- DeepEval `Golden` and `ConversationalGolden` are Pydantic `BaseModel`s — [DeepEval datasets](https://deepeval.com/docs/evaluation-datasets)
- Inspect accepts a frozen Pydantic model to type sample metadata, e.g. `class PopularityMetadata(BaseModel, frozen=True): category: str; label_confidence: float` — [Inspect datasets](https://inspect.aisi.org.uk/datasets.html)
- Langfuse datasets can declare `input_schema`/`expected_output_schema` (JSON Schema). Invalid items are rejected with error messages, and this is also configurable in the UI — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- promptfoo HF `limit` is validated before fetch: it must be a finite, non-negative integer, and `limit=0` returns nothing without a request — [HF datasets source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/huggingface-datasets.md)

### Inferences
- One Pydantic model can be the single source of truth: validate at load, and emit `model_json_schema()` as a published `config-schema.json` for the YAML modeline. This avoids hand-maintaining two schemas.

### Gaps
- Whether lm-eval or OpenAI Evals ship a JSON Schema for their YAML wasn't found. lm-eval validates through its Python `TaskConfig` dataclass (not verified this session).

---

## Q6. Templating for prompts and requests

### Takeaway
promptfoo uses **Nunjucks** (Jinja-like JS) for prompts, assertion values and chat-message assembly. lm-eval uses **Jinja2** in `doc_to_text/target/choice`. OpenAI Evals' model-graded prompts use Python `{key}` format placeholders. The recurring pitfall is JSON escaping when templating chat arrays.

### Cited Findings
- promptfoo prompts are Nunjucks templates. `vars` can be nested objects or arrays, and custom filters are registered through `nunjucksFilters` — [guide.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/guide.md); [config-schema.json](https://promptfoo.dev/config-schema.json)
- If a prompt file is valid JSON, vars are auto-escaped. When the file isn't valid JSON (e.g. it contains `{% for %}`), use the `dump` filter. Verbatim history template excerpt: `"content": {{ system_message | dump }}` … `{% for message in messages %}{% for role, content in message %}` — [chat.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/chat.md)
- Assertion values are templated too, e.g. `value: '{{expectedHelloWorld}}'` in scenarios — [scenarios.md source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/scenarios.md)
- HF-loaded tests have var expansion **disabled**, and `options.disableVarExpansion` exists per test, which prevents template injection from data — [HF datasets source](https://github.com/promptfoo/promptfoo/blob/main/site/docs/configuration/huggingface-datasets.md); [Configuration reference](https://www.promptfoo.dev/docs/configuration/reference/)
- lm-eval: `doc_to_text: "Question: {{question}}\nAnswer:"` (Jinja2), with `!function` as the escape to Python — [gsm8k.yaml](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/lm_eval/tasks/gsm8k/gsm8k.yaml); [task_guide.md](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/task_guide.md)
- OpenAI Evals model-graded prompts are filled from `{key}` placeholders, taken from the data or from `args` — [eval-templates.md](https://github.com/openai/evals/blob/main/docs/eval-templates.md)

### Inferences
- For a Python tester, Jinja2 with a `SandboxedEnvironment`, `StrictUndefined` and a `tojson` filter (the counterpart of Nunjucks `dump`) covers the same ground. Rendering structured `messages` natively instead of templating JSON text avoids the escaping problem entirely. Data-sourced values should not be re-expanded as templates.

### Gaps
- Inspect's prompt templating (`prompt_template()` solver) wasn't fetched this session.

---

## Q7. Gap analysis: our schema vs. observed conventions

Our schema: `id, test_source, dataset_version, category, difficulty, prompt, expected_answer, oracle_type (exact_match | regex_match | keyword_match | numeric_tolerance | json_schema | word_overlap | composite), metadata`. Datasets are frozen with a SHA-256 of canonical JSON.

### Takeaway
Our core fields map cleanly onto the industry triple of input, reference and metadata, and our hash-based freezing is stronger than any tool's built-in versioning. The main gaps are: **structured chat input (system prompt / multi-turn)**, **RAG context**, **multiple assertions per case with weights and thresholds**, **tags/splits**, **review status and provenance**, and **model-graded / operational oracles**.

### Cited Findings (mapping evidence)
- `prompt` ↔ `input` (Inspect/DeepEval/Langfuse/OpenAI Evals) or `vars` (promptfoo). Everyone else allows `input` to be a **chat message list** (Inspect `str | list[ChatMessage]`, OpenAI Evals chat-format `input`) or arbitrary JSON (Langfuse) — [Inspect datasets](https://inspect.aisi.org.uk/datasets.html); [build-eval.md](https://github.com/openai/evals/blob/main/docs/build-eval.md); [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- `expected_answer` ↔ `expected_output`/`target`/`ideal`/`reference`. Inspect and OpenAI Evals allow a **list of acceptable answers** (`str | list[str]`) — [Inspect datasets](https://inspect.aisi.org.uk/datasets.html); [build-eval.md](https://github.com/openai/evals/blob/main/docs/build-eval.md)
- One `oracle_type` per case ↔ promptfoo's **list of assertions per case**, each with `weight`/`threshold`/`metric`/`not-`, plus a test-level `threshold` and suite-level `defaultTest.assert` — [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/)
- `category`/`difficulty` ↔ promptfoo `metadata` + `--filter-metadata`, LangSmith `splits` + metadata filters, and Inspect typed metadata — [Test cases](https://www.promptfoo.dev/docs/configuration/test-cases/); [LangSmith manage datasets](https://docs.langchain.com/langsmith/manage-datasets)
- `test_source` ↔ Langfuse `sourceTraceId`/`sourceObservationId`, which point at a specific trace — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets)
- `dataset_version` + SHA-256 ↔ Langfuse/LangSmith timestamp versions and tags, OpenAI Evals `.v0` IDs, lm-eval `metadata.version` — [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets); [LangSmith manage datasets](https://docs.langchain.com/langsmith/manage-datasets); [build-eval.md](https://github.com/openai/evals/blob/main/docs/build-eval.md)

### Inferences (gaps and suggested additive fields; all optional so frozen hashes of old datasets stay valid)
1. **System prompt / multi-turn:** add an optional `messages: [{role: system|user|assistant|tool, content}]` as an alternative to `prompt`, with exactly one of the two allowed. Optionally add a suite-level `system_prompt` default. For *simulated* multi-turn, a DeepEval-style `scenario` + `expected_outcome` is a separate case kind and can be deferred.
2. **RAG context:** add an optional `context: list[str]`. It is the reference/retrieved passages, rendered into the prompt and available to faithfulness checks. This follows promptfoo `vars.context` (string or array), DeepEval `context`/`retrieval_context` and Ragas `reference_contexts`.
3. **Multiple acceptable answers:** allow `expected_answer: str | list[str]`, as Inspect and OpenAI Evals do.
4. **Per-case checks, weights, thresholds:** let a case carry `assertions: [{type, value, weight=1, threshold?, negate?}]` plus a case `threshold`. Today's `oracle_type` + `expected_answer` stays as the shorthand for a single assertion, much as promptfoo's unprefixed `__expected` means `equals`. Our `composite` oracle is the counterpart of `assert-set`.
5. **Missing oracle families compared with the norm:** model-graded rubric (`llm-rubric`), embedding similarity (`similar` + threshold), `starts_with`, `is_json` (vs full `json_schema`), operational checks (`latency`, `cost`, `is_refusal`), and negation. `numeric_tolerance`, `keyword_match` and `word_overlap` are already covered by our schema, where other tools need code (`javascript`) or regex extraction (lm-eval filters).
6. **Tags/splits:** add `tags: list[str]` (and optionally `split`) beside `category`/`difficulty`, enabling filtering like `--filter-metadata`.
7. **Curation lifecycle:** add `status: draft|approved|archived`, which mirrors DeepEval `finalized` and Langfuse `ARCHIVED`. Extend `test_source` into provenance: `{kind: manual|synthetic|trace|regression, ref, generator?}`.
8. **Extraction before scoring:** an optional `extract` regex or transform per case/suite (lm-eval `filter_list`, promptfoo `transform`) would cut composite-oracle complexity.
9. **Config file:** one YAML with `version`, `description`, `providers/targets`, `prompts` (templates), `defaults` (≈`defaultTest`: assertions, threshold, grader model, generation params), `datasets: [file://...jsonl | csv]` and `run` options (`concurrency`, `repeat`, `timeout`, `cache`). Publish a JSON Schema generated from the Pydantic model for the `yaml-language-server` modeline.

### Gaps
- Whether adding optional fields would change our canonical-JSON hashes depends on how our canonicalizer treats absent vs `null` keys. This needs checking in our code before adopting the additions; the codebase was not examined in this research.
