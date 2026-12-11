# CI/CD integration patterns for LLM evaluation tools (regression gating, exit codes, JUnit XML)

Research date: 2026-12-11. Every version noted below is the one shown on the source page at fetch time. All YAML marked "copied" comes from the source page (some pages were condensed by the fetch tool, which is noted where it happened). YAML marked "proposed" is my own synthesis for `llmrel` and is not copied from any source.

## 1. promptfoo: exit codes, thresholds, output formats, GitHub Action, caching

### Takeaway
`promptfoo eval` uses a dedicated exit code, **100**, for "tests failed or pass rate below threshold", and **1** for other errors. The code can be overridden with `PROMPTFOO_FAILED_TEST_EXIT_CODE`, and the threshold is set with `PROMPTFOO_PASS_RATE_THRESHOLD` (a percentage, default 100). `-o` takes several files and picks the format from the extension (json, csv, html, yaml, jsonl, txt, xml, `junit.xml`). The `promptfoo/promptfoo-action@v1` GitHub Action re-runs the edited prompts before and after the change on a PR and posts a comment that links to a web viewer. CI caching is done by persisting `PROMPTFOO_CACHE_PATH` with a key built from a hash of the prompt files.

### Cited Findings
- **Exit codes:** `promptfoo eval` will "return exit code `100` when there is at least 1 test case failure". The same code is returned when the pass rate falls below the threshold. Other errors return exit code `1`. — [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/)
- `PROMPTFOO_FAILED_TEST_EXIT_CODE`: "Override the exit code when there is at least 1 test case failure" (default 100). `PROMPTFOO_PASS_RATE_THRESHOLD`: "Set a minimum pass rate threshold (as a percentage)". If unset, the threshold is 100, so no failures are allowed. — [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/)
- The variable name `PROMPTFOO_FAIL_ON_THRESHOLD` that the assignment mentions does **not** appear on the current CLI or CI/CD pages. The documented variables are the two above. — [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/), [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/)
- The CI/CD page documents `--fail-on-error` ("Fail on any test failures"), e.g. `npx promptfoo@latest eval --fail-on-error`. The CLI reference page does not list this flag, so the two pages disagree. — [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/) vs [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/)
- **Output formats:** `-o, --output <paths...>` accepts the extensions csv, txt, json, jsonl, yaml, yml, html, xml and `junit.xml`. — [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/)
- Several outputs can be written in one run: `npx promptfoo@latest eval -o results.json -o report.html -o results.junit.xml`. — [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/) (page "Last updated on Dec 10, 2026"; examples use `npx promptfoo@latest` and Node 24)
- **Custom gating in the official CI docs:**
  - A shell script computes the pass rate from `results.json` with `jq`/`bc` and exits 1 if it is below 95%.
  - The GitHub Actions and Jenkins examples fail when `stats.failures > 0`. The Jenkins version uses `readJSON` plus `error(...)`.
  - So the vendor's own CI docs gate on the JSON output rather than on the exit code alone. — [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/)
- **GitLab example** (summarized by the fetch tool):
  - image `node:24`
  - runs the eval with `--share` and JSON, HTML and JUnit outputs
  - caches `.cache/promptfoo` with key `${CI_COMMIT_REF_SLUG}-promptfoo`
  - registers the JUnit file under `artifacts:reports:junit`
  - — [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/)
- **Repeats and re-running failures:**
  - `--repeat <number>`: "Number of times to run each test".
  - `--no-cache`: "Do not read or write results to disk cache".
  - `--filter-failing <path or id>` re-runs tests that failed in a previous eval. The related flags are `--filter-failing-only` and `--filter-errors-only`.
  - Concurrency is `-j, --max-concurrency`.
  - — [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/)
- **Caching variables:** `PROMPTFOO_CACHE_PATH` (e.g. `~/.cache/promptfoo`) and `PROMPTFOO_CACHE_TTL` (example `86400`, i.e. 24 h).
  - GitHub cache key example: built from `runner.os`, `promptfoo` and `hashFiles('prompts/**')`.
  - Generic key: `promptfoo-` plus a hash of `prompts/**` and `promptfooconfig.yaml`.
  - Troubleshooting advice: make sure the cache key includes all relevant files.
  - — [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/)
- **GitHub Action `promptfoo/promptfoo-action@v1`:**
  - Inputs: `github-token` (required), `prompts` (required glob), `config` (required), `openai-api-key` (optional), `cache-path` (optional).
  - "On pull requests that modify a prompt, the action runs a full before-vs-after evaluation of the edited prompts" and posts a PR comment linking to the web viewer.
  - Needs `pull-requests: write`.
  - Uses `PROMPTFOO_CONFIG_DIR` and `PROMPTFOO_CACHE_PATH`.
  - The page does not say how the "before" state is produced.
  - — [promptfoo GitHub Action docs](https://www.promptfoo.dev/docs/integrations/github-action/)
- Copied example workflow:
  ```yaml
  name: 'Prompt Evaluation'
  on:
    pull_request:
      paths:
        - 'prompts/**'
  jobs:
    evaluate:
      runs-on: ubuntu-latest
      permissions:
        pull-requests: write
      steps:
        - name: Set up Node.js
          uses: actions/setup-node@48b55a011bda9f5d6aeb4c2d9c7362e8dae4041e # v6
          with:
            node-version: '24'
        - name: Set up promptfoo cache
          uses: actions/cache@v4
          with:
            path: ~/.cache/promptfoo
            key: ${{ runner.os }}-promptfoo-v1
            restore-keys: |
              ${{ runner.os }}-promptfoo-
        - name: Run promptfoo evaluation
          uses: promptfoo/promptfoo-action@v1
          with:
            openai-api-key: ${{ secrets.OPENAI_API_KEY }}
            github-token: ${{ secrets.GITHUB_TOKEN }}
            prompts: 'prompts/**/*.json'
            config: 'prompts/promptfooconfig.yaml'
            cache-path: ~/.cache/promptfoo
  ```
  — [promptfoo GitHub Action docs](https://www.promptfoo.dev/docs/integrations/github-action/)

### Inferences
- promptfoo uses a distinct exit code for "evaluation failed" (100) and keeps 1 for "tool or infrastructure error". This lets a CI script tell a real quality regression apart from a broken run (no API key, provider outage). `llmrel` should make the same distinction, though not necessarily with 100 (see section 7).
- promptfoo's gate is an absolute pass-rate threshold per run, not a statistical comparison. The "before/after" in the Action is shown to humans in a PR comment; it is not a significance test. A McNemar-based gate would be a real differentiator.
- Caching LLM responses keyed on the prompt files is the norm. A cache hit hides nondeterminism, though: a cached candidate run is not an independent sample, so `llmrel` should record in its report whether a run used the cache.

### Gaps
- The exact JUnit XML that promptfoo writes (how testcases are named, what goes into `<failure message>`) was not inspected.
- How the Action builds its "before" state (checking out the base ref vs. a stored result) is not documented on the page.
- The CI/CD page and the CLI page disagree about `--fail-on-error`. I could not check the source code to settle which is current.

## 2. DeepEval: `deepeval test run`, `assert_test`, CI docs, exit codes

### Takeaway
DeepEval is built on pytest. Tests call `assert_test(...)` inside pytest-style functions, and `deepeval test run file.py` is the recommended CI entry point. Its flags cover parallelism (`-n`), cache (`-c`), ignoring errors (`-i`), repeats (`-r`), identifier (`-id`), display filter (`-d`) and an official baseline (`-o/--official`). It handles flakiness with `flaky=True`, which turns failures into warnings. The DeepEval docs do not document exit codes or JUnit output. Because it wraps pytest, the pytest conventions presumably apply, but this is not confirmed.

### Cited Findings
- **How tests are written:**
  - Tests call `assert_test()` with `golden=` plus `metrics=`, or with `test_case=` plus `metrics=` and/or `classifiers=`.
  - Tests are parametrized over goldens with `@pytest.mark.parametrize`.
  - TypeScript uses Vitest with `expect(...).toPass(metrics, options)`.
  - Running plain pytest works but is "highly not recommended" compared with `deepeval test run`.
  - — [DeepEval: Unit Testing in CI/CD](https://deepeval.com/docs/evaluation-unit-testing-in-ci-cd)
- **GitHub Actions example** (summarized by the fetch tool):
  - triggers on push and PR to `main`
  - Python 3.10 with Poetry, then `poetry run deepeval test run test_llm_app.py`
  - secrets `OPENAI_API_KEY` (for the judge) and optional `CONFIDENT_API_KEY` (for reporting)
  - — [DeepEval: Unit Testing in CI/CD](https://deepeval.com/docs/evaluation-unit-testing-in-ci-cd)
- **Baseline handling:** `--official` / `-o` marks a run as the official baseline on Confident AI, and the docs recommend doing this on the main branch. It requires `CONFIDENT_API_KEY`; without the key, results stay local. — [DeepEval: Unit Testing in CI/CD](https://deepeval.com/docs/evaluation-unit-testing-in-ci-cd)
- **Flakiness:** `flaky=True` on a test case or metric makes a failure print a warning instead of failing. The failure is still recorded in the run results. — [DeepEval: Unit Testing in CI/CD](https://deepeval.com/docs/evaluation-unit-testing-in-ci-cd)
- **Flags:**
  - `-n` "Evaluate each test case in parallel… how many processes to use"
  - `-c` read from the local deepeval cache
  - `-i` "Ignore errors for metric executions during a test run"
  - `-r` "Repeat each test case… how many times to rerun each test case"
  - `-v` verbose
  - `-s` skip metric executions
  - `-id` identifier
  - `-d` "all"/"passing"/"failing"
  - `-o/--official`
  - In TypeScript, `-i` means `--identifier`, and ignoring errors is spelled `--ignore-errors`.
  - — [DeepEval flags and configs](https://deepeval.com/docs/evaluation-flags-and-configs)
- Neither DeepEval page documents exit codes, `-x` (exit on first failure), pass-through of pytest arguments, or `--junitxml`. — [DeepEval flags and configs](https://deepeval.com/docs/evaluation-flags-and-configs), [DeepEval CI/CD](https://deepeval.com/docs/evaluation-unit-testing-in-ci-cd)
- **pytest exit codes (the reference convention DeepEval inherits):**
  - 0 = all collected tests passed
  - 1 = some tests failed
  - 2 = interrupted by the user
  - 3 = internal error
  - 4 = command-line usage error
  - 5 = no tests collected
  - 6 = maximum warnings exceeded (`--max-warnings`)
  - These are exposed as `pytest.ExitCode`.
  - — [pytest exit codes](https://docs.pytest.org/en/stable/reference/exit-codes.html)

### Inferences
- DeepEval's `flaky=True` is effectively a per-test quarantine. Quarantine (run it, record it, don't gate on it) is a pattern worth copying in `llmrel` as an item- or slice-level flag.
- The "official run on main = baseline" model is the SaaS version of storing a baseline artifact from the default branch. `llmrel` can do the same without a SaaS by storing the main-branch run file as a CI artifact or committing it to git.

### Gaps
- DeepEval's actual exit code on assertion failure, and whether `deepeval test run` forwards `--junitxml` to pytest, are undocumented. Confirming either would need a local test or a source read.

## 3. Other tools: Inspect AI, lm-evaluation-harness, Braintrust, LangSmith, Langfuse, Giskard

### Takeaway
- **Braintrust** has the most complete PR-gating story: `braintrustdata/eval-action` v3.2.0 posts a PR comment, picks a baseline from git history (which needs `fetch-depth: 0`), exposes regression counts as step outputs, and can fail on regression.
- **Inspect AI** focuses on resumable, auto-retrying eval sets and returns a success boolean from Python.
- **LangSmith** ships a pytest plugin (`--langsmith-output`, a VCR-style test cache).
- **Giskard v3** saves scan suites as JSON in git and can export JUnit XML.
- I found no first-party CI gating docs for lm-evaluation-harness or Langfuse within this research budget.

### Cited Findings
- **Braintrust action** (`braintrustdata/eval-action`, pinned by SHA to `v3.2.0` in the docs):
  - Inputs: `api_key`, `runtime` (`node`/`python`/`go`), `paths`, `root`, `package_manager` (`uv`), `report_scores`/`report_metrics` filters, `fail_on_regression`, `comment`.
  - Outputs: `score_regressions`, `metric_regressions`, `summaries` (JSON), `comment_url`.
  - — [Braintrust: Run in CI](https://docs.braintrust.dev/evaluate/run-in-ci)
- **Braintrust baseline:** "`fetch-depth: 0` lets Braintrust pick a baseline experiment from the branch's git history". Without full history it "falls back to the project's most recent experiment, which may come from another branch". — [Braintrust: Run in CI](https://docs.braintrust.dev/evaluate/run-in-ci)
- **Braintrust PR comments and gating:**
  - The comment is updated as each experiment finishes.
  - If an eval fails, the step fails.
  - For a custom threshold, read `score_regressions` in a later step; the docs' example fails when it exceeds 5.
  - Gating is done by making the job a required status check.
  - `bt eval` exits non-zero if any eval throws. Custom pass/fail logic goes through `Reporter()`, whose `reportRun` return value decides the exit.
  - Other flags: `--no-input`, `--json`, `--first N`, `--sample N` (smoke subsets).
  - — [Braintrust: Run in CI](https://docs.braintrust.dev/evaluate/run-in-ci)
- Copied (condensed by the fetch tool) Braintrust workflow:
  ```yaml
  name: Run evaluations
  on:
    pull_request:
      branches: [main]
  permissions:
    pull-requests: write
    contents: read
  jobs:
    evaluate:
      runs-on: ubuntu-latest
      steps:
        - uses: actions/checkout@v4
          with:
            fetch-depth: 0
        - uses: actions/setup-node@v4
          with:
            node-version: 24
        - run: npm install
        - name: Run evals
          uses: braintrustdata/eval-action@773c1aad0f118c563e656f9fd9b5c5c3bc38e930 # v3.2.0
          with:
            api_key: ${{ secrets.BRAINTRUST_API_KEY }}
            runtime: node
  ```
  — [Braintrust: Run in CI](https://docs.braintrust.dev/evaluate/run-in-ci)
- **Inspect AI eval sets:**
  - Failed tasks are retried automatically. `--retry-attempts` defaults to 10. `--retry-wait` defaults to 30 s with exponential backoff, and together with `--retry-connections` applies only with `--no-retry-immediate`.
  - To resume, "simply re-execute the same command and any work not yet completed will be scheduled". Samples are reused only if they have stable IDs.
  - `eval_set()` returns "a tuple of bool (whether all tasks completed successfully) and a list of EvalLog headers".
  - The page does not document the CLI exit status.
  - — [Inspect AI: Eval Sets](https://inspect.aisi.org.uk/eval-sets.html)
- **LangSmith pytest plugin:**
  - Ships with the SDK and is auto-registered through the pytest11 entry point. Tests use the `@pytest.mark.langsmith` marker.
  - `pytest --langsmith-output tests` gives rich output. The flag was renamed from `--output=langsmith` after langsmith 0.3.3 because it collided with other plugins (issue #1469).
  - Rich output does not work with pytest-xdist.
  - — [LangSmith pytest docs](https://docs.langchain.com/langsmith/pytest), [langsmith-sdk issue #1469](https://github.com/langchain-ai/langsmith-sdk/issues/1469)
- **LangSmith CI caveats** (third-party write-up via search snippet; not verified first-hand):
  - With `LANGSMITH_TEST_TRACKING=false` plus `--langsmith-output`, pytest stops with INTERNALERROR and exit code 3.
  - `LANGSMITH_TEST_CACHE` (the `langsmith[vcr]` extra) caches calls.
  - PR #3402 changed the pass rate to count skipped and errored tests, and restored pytest's summary line (tested against langsmith 0.12.1).
  - — [langsmith-sdk PR #3402](https://github.com/langchain-ai/langsmith-sdk/pull/3402); remaining claims via search summary of [LangSmith pytest docs](https://docs.langchain.com/langsmith/pytest)
- **Giskard v3** (snippets from search results, not fetched in full):
  - Generate the scan suite once and save it as JSON (`suite.model_dump_json()`), committed to git, "treat regeneration as a deliberate, reviewable act".
  - CI loads it with `Suite.model_validate_json(...)` and runs it. Only the LLM judge needs a key.
  - The docs warn that LLM-judge verdicts can flip between runs.
  - The Giskard Checks CI guide runs `-m "not llm"` tests on every push and LLM tests only on `main`.
  - — [Giskard: Run the Scan in CI](https://docs.giskard.ai/oss/scan/how-to/scan-in-ci), [Giskard: Save and Version a Scan Suite](https://docs.giskard.ai/oss/scan/how-to/save-and-version-suites), [Giskard Checks CI/CD](https://docs.giskard.ai/oss/checks/how-to/ci-cd)
- Giskard JUnit export: one `<testsuite>` with one `<testcase>` per scenario, called as `result.to_junit_xml("giskard-scan.xml")` according to a third-party Dec 2026 tutorial. — [testmuai Giskard v3 tutorial](https://www.testmuai.com/blog/giskard/) (secondary source)

### Inferences
- Across the vendors, PR gating has three parts:
  1. a required status check (exit code)
  2. a PR comment / summary for humans
  3. a baseline chosen automatically from main-branch history
- `llmrel` can provide all three without a SaaS: exit code, Markdown summary, and a baseline file fetched from the default branch.
- Braintrust's "regression count" outputs make the gate policy (tolerate up to N regressions) a CI-side decision. `llmrel` could expose its decision and counts as machine-readable JSON so pipelines can override the policy.
- Giskard's "commit the generated suite to git" matches the idea of a versioned, curated `llmrel` dataset. The item IDs must be stable for paired (McNemar) comparisons across runs.

### Gaps
- **lm-evaluation-harness:** no CI or regression-gating docs were fetched. To my knowledge it has no built-in gate (it writes results JSON), but that is unverified in this research.
- **Langfuse:** no CI-specific docs were fetched.
- **Inspect AI:** the CLI exit code of `inspect eval` / `inspect eval-set` on task failure is undocumented on the fetched page.

## 4. JUnit XML format and what GitLab, GitHub (dorny / mikepenz), Jenkins and Azure DevOps parse

### Takeaway
There is no official JUnit XML spec. The de facto structure is `testsuites > testsuite > testcase > (failure|error|skipped), system-out, system-err, properties`. Consumers parse only a subset:
- **GitLab** reads testcase `classname`, `name`, `file`, `time`, failure/error/skipped text and testcase-level `system-out`. It ignores `properties` and suite counts.
- **Azure DevOps** maps testcase `name`, `time` and `classname`, failure `message` and text, testcase `system-out`, and suite `timestamp` and `hostname`.
- **Jenkins** marks the build UNSTABLE (not FAILED) on failures by default.

Emit a conservative subset with unique, stable testcase names, and put key numbers in the `<failure message>` and text.

### Cited Findings
- **Structure** (testmoapp de facto reference):
  - `<testsuites>` root (may be omitted when there is one top-level suite).
  - `<testsuite>` can nest.
  - A `<testcase>` "passes unless a result element is present" (`skipped`, `failure`, `error`).
  - failure = "one of the assertions/checks failed"; error = "unexpected error during execution".
  - `system-out` / `system-err` are allowed at suite and case level.
  - `properties/property name value` are allowed at suite and case level; some tools accept text content for multi-line values.
  - "There is no official specification … original XSD files are usually outdated." Not all tools support testcase properties, attachments and type hints.
  - — [testmoapp/junitxml](https://github.com/testmoapp/junitxml)
- **Attributes:**
  - testsuites: `name tests failures errors skipped assertions time timestamp`
  - testsuite: the same plus `file`
  - testcase: `name classname assertions time file line`
  - `time` is in seconds, `timestamp` in ISO 8601.
  - Attachments use `[[ATTACHMENT|path]]` inside `system-out` (originating in Jenkins); properties can also be written as `[[PROPERTY|name=value]]`.
  - — [testmoapp/junitxml](https://github.com/testmoapp/junitxml)
- **GitLab parsing (`artifacts:reports:junit`):**

  | Element | Parsed |
  |---|---|
  | `testsuites` | `time` |
  | `testsuite` | `name`, `time` |
  | `testcase` | `classname` (shown as suite), `name`, `file`, `time` |
  | `failure` / `error` | message and stack trace (content) |
  | `skipped` | skip reason (content) |
  | `system-out` / `system-err` | content, testcase level only |

  **Not parsed:** testsuite `tests/failures/errors/timestamp`, testcase `assertions/line/status`, `properties`, suite-level `system-out`. — [GitLab unit test reports](https://docs.gitlab.com/ci/testing/unit_test_reports/)
- **GitLab limits and behavior:**
  - Each JUnit file must be under **30 MB**, and all JUnit files for a job under **100 MB** in total.
  - "If test names are duplicated, only the first is kept."
  - Reports **do not change job status**: "Your script must exit with a non-zero status to fail the job."
  - Screenshots use `[[ATTACHMENT|/path]]` in testcase `system-out`, relative to `$CI_PROJECT_DIR`.
  - — [GitLab unit test reports](https://docs.gitlab.com/ci/testing/unit_test_reports/)
- **GitLab MR comparison:** the MR widget compares with the target branch and classifies tests as **Newly failed**, **Newly encountered errors**, **Existing failures** and **Resolved failures**. It also shows a count of tests that failed on the default branch in the last 14 days. Test search went GA in GitLab 19.7 (flag `junit_test_report_search`, introduced 19.5). Available on all tiers, including Self-Managed. — [GitLab unit test reports](https://docs.gitlab.com/ci/testing/unit_test_reports/)
- **Jenkins `junit` plugin** (version `1469.v02de3db_35324`, requires Jenkins 2.589):
  - Syntax: `junit 'test-results.xml'` or `junit skipMarkingBuildUnstable: true, testResults: '...'`.
  - Other options: `skipMarkingStageUnstable`, `skipPublishingChecks`, `withChecks('name')`.
  - By default, a test failure marks the build **UNSTABLE**, and missing or empty result files fail the build unless "Allow empty results" is set.
  - Output from passing tests is truncated by default; output from failed tests is always kept. No numeric limit is given.
  - — [Jenkins JUnit plugin](https://plugins.jenkins.io/junit/)
- **Azure DevOps `PublishTestResults@2`** (page updated 2026-09-23):
  - `testResultsFormat: JUnit|NUnit|VSTest|XUnit|CTest`
  - `failTaskOnFailedTests` (default false)
  - `failTaskOnMissingResultsFile` (default false)
  - `mergeTestResults`
  - `testRunTitle`
  - — [Azure PublishTestResults@2](https://learn.microsoft.com/en-us/azure/devops/pipelines/tasks/reference/publish-test-results-v2)
- **Azure JUnit field mapping:**

  | Azure field | JUnit source |
  |---|---|
  | Title | `testcase@name` |
  | Duration | `testcase@time` |
  | Date started | `testsuite@timestamp` |
  | Outcome | Failed if `failure` or `error` exists; Not Executed if `skipped`; otherwise Passed |
  | Error message | `failure@message` / `error@message` / `skipped@message` |
  | Stack trace | failure/error inner text |
  | Console log | testcase `system-out` |
  | Agent name | `testsuite@hostname` |
  | Test file | `testcase@classname` |
  | Owner | `testcase@owner` |

  - The fully qualified test name has a **512-character limit**.
  - JUnit attachments come from `[[ATTACHMENT|filePath]]` in testcase `system-out` (not available in Azure DevOps Server 2022.1 and lower).
  - — [Azure PublishTestResults@2](https://learn.microsoft.com/en-us/azure/devops/pipelines/tasks/reference/publish-test-results-v2)
- **GitHub `dorny/test-reporter@v3`:**
  - Reporters include `java-junit`, `jest-junit` and `python-xunit`.
  - `fail-on-error` (default true), `fail-on-empty` (default true), `max-annotations` (default 10, must be ≤50).
  - "Maximum report size is 65535 bytes"; the suite/test lists are auto-shortened when the limit is exceeded.
  - Fork PRs get a read-only token. The fix is a two-workflow pattern: `pull_request` uploads an artifact, and `workflow_run` with `checks: write` publishes it.
  - — [dorny/test-reporter](https://github.com/dorny/test-reporter)
- Copied dorny example:
  ```yaml
  permissions:
    contents: read
    actions: read
    checks: write
  # ...
        - name: Test Report
          uses: dorny/test-reporter@v3
          if: ${{ !cancelled() }}
          with:
            name: JEST Tests
            path: reports/jest-*.xml
            reporter: jest-junit
  ```
  — [dorny/test-reporter](https://github.com/dorny/test-reporter)
- **GitHub `mikepenz/action-junit-report@v6`:**
  - `report_paths` (default `**/junit-reports/TEST-*.xml`), `fail_on_failure`, `require_tests`, `annotate_only`, `include_passed`, `check_name` (default "JUnit Test Report"), `detailed_summary`.
  - `comment` (posts the summary as a PR comment, default false) and `updateComment` (default true).
  - `annotations_limit` (default no limit) and `max_test_cases`.
  - Parses `<failure>`/`<error>`, nested suites and retries (`check_retries`).
  - Recommended step condition: `if: success() || failure()`.
  - — [mikepenz/action-junit-report](https://github.com/mikepenz/action-junit-report)
- **GitHub native limits:**
  - `GITHUB_STEP_SUMMARY`: "each step is restricted to a maximum size of 1MiB", and "A maximum of 20 job summaries from steps are displayed per job".
  - Annotation syntax: `::error file={name},line={line},endLine={endLine},title={title}::{message}`.
  - — [GitHub workflow commands](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands)

### Inferences
- **Portable subset that all four consumers handle.** Each element is listed with the consumer reason:
  - `<testsuites>` root containing `<testsuite name tests failures errors skipped time timestamp hostname>`. Azure uses `timestamp` and `hostname`; GitLab ignores the counts, but other tools use them.
  - `<testcase classname name time>`. `classname` is shown as the suite in GitLab and as the test file in Azure.
  - `<failure message type>` with a text body. Azure shows `message` as the error and the body as the stack trace; GitLab shows the body.
  - `<error>` for infrastructure errors.
  - `<skipped message>` for inconclusive or quarantined items.
  - Testcase-level `<system-out>`. GitLab and Azure ignore suite-level output.
  - `<properties>` are fine to emit for machines (Jenkins `keepProperties`, Testmo), but **don't rely on them for humans**: GitLab ignores them and Azure doesn't map them.
- **Testcase names must be unique** (GitLab drops duplicates), **stable across runs** (GitLab's new/resolved comparison needs the same name on both branches) and **≤512 chars** for `classname.name` (Azure).
- **Every consumer's default treats any `<failure>` as "red":**
  - Jenkins: UNSTABLE
  - dorny: `fail-on-error: true`
  - mikepenz: `fail_on_failure`
  - Azure: `failTaskOnFailedTests`
  - GitLab: shows it in red

  So the JUnit file that gates should contain `<failure>` **only for gate violations** (significant regressions), not for every item the model got wrong. Otherwise items that fail on both branches would turn every pipeline red. Per-item outcomes belong in a separate, optional JUnit file, or as passing testcases whose `system-out` explains the result. GitLab's "Existing failures" view does handle per-item files well, so an opt-in per-item file is still useful there.
- Keep `system-out` small: prompts and outputs can be large. GitLab's limits are 30 MB per file and 100 MB per job, and dorny's summary is capped at 64 KiB. Truncate per-item outputs and link to the full JSON artifact.

### Gaps
- I did not find GitLab's maximum number of test cases (it is on a linked GitLab.com limits page that was not fetched).
- Which XML elements Jenkins parses is not enumerated on the plugin page.
- windyroad's JUnit.xsd (which Azure links to) was not fetched for exact XSD constraints.
- The exact annotation-count limits on GitHub check runs are not stated on the workflow-commands page. dorny caps its own annotations at 50.
- **SARIF:** I found no LLM-eval tool that emits SARIF. SARIF is a static-analysis result format, so this is unverified and probably a poor fit for eval results. I did not research it further.

## 5. GitLab CI and Jenkins patterns for enterprises (on-prem, self-hosted runners, GPU, internal endpoints)

### Takeaway
On GitLab, the documented pattern is:
- the job script returns a non-zero exit code to gate the pipeline
- `artifacts:reports:junit` with `when: always` renders results and gives the MR widget its comparison with the target branch
- `cache:` keyed per branch holds the eval cache

On Jenkins, a stage runs the CLI, `junit` publishes results (UNSTABLE on failures by default), and either the CLI exit code or `error()` fails the build. Neither vendor doc covers GPU runners or internal model endpoints specifically. Those are general runner tagging and credentials concerns.

### Cited Findings
- GitLab: reports don't change job status. Use `artifacts:when: always` so reports upload when the job fails. The `junit` path accepts a file, glob or array, but not directories. — [GitLab unit test reports](https://docs.gitlab.com/ci/testing/unit_test_reports/)
- Copied-equivalent GitLab job (the fetch tool rendered the page's RSpec example):
  ```yaml
  rspec:
    stage: test
    script:
      - bundle exec rspec --format RspecJunitFormatter --out report.xml
    artifacts:
      when: always
      paths:
        - report.xml
      reports:
        junit: report.xml
  ```
  — [GitLab unit test reports](https://docs.gitlab.com/ci/testing/unit_test_reports/)
- promptfoo's GitLab example caches `.cache/promptfoo` keyed `${CI_COMMIT_REF_SLUG}-promptfoo` and publishes `artifacts:reports:junit`. Its Jenkins example uses credentials for the API key, `readJSON` on `results.json`, and `error(...)` if failures > 0. — [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/)
- Jenkins `junit` options: `skipMarkingBuildUnstable` and `skipMarkingStageUnstable`. Checks publishing to GitHub requires the GitHub Checks plugin and a GitHub App. — [Jenkins JUnit plugin](https://plugins.jenkins.io/junit/)
- Giskard Checks: run the cheap `-m "not llm"` tests on every pipeline and the LLM-backed tests only on `main`, which keeps costs down. — [Giskard Checks CI/CD](https://docs.giskard.ai/oss/checks/how-to/ci-cd) (via search summary)

### Inferences
- **Proposed** GitLab job for `llmrel`. This is not copied from any source. `tags:` routes the job to a self-hosted runner that can reach internal endpoints or has a GPU. The baseline comes from a main-branch artifact.
  ```yaml
  llm-regression:
    stage: test
    tags: [llm-internal]            # self-hosted runner with access to the internal model endpoint / GPU
    rules:
      - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    variables:
      LLMREL_CACHE_DIR: .cache/llmrel
    cache:
      key: llmrel-$CI_COMMIT_REF_SLUG
      paths: [.cache/llmrel]
    script:
      - llmrel run --config llmrel.yaml --baseline baseline/run.json
          --out run.json --junit llmrel-junit.xml --summary-md llmrel-summary.md
    artifacts:
      when: always
      paths: [run.json, llmrel-junit.xml, llmrel-summary.md]
      reports:
        junit: llmrel-junit.xml
  ```
  On the default branch, a separate job saves `run.json` as the next baseline. It can be fetched in MR pipelines either through `needs:project`/job-artifact download from the latest successful main pipeline or from a committed `baseline/run.json`. The exact GitLab artifact-download API was not verified in this research.
- **Proposed** Jenkins stage, also my own synthesis:
  ```groovy
  stage('LLM regression') {
    agent { label 'llm-internal' }
    steps {
      withCredentials([string(credentialsId: 'model-endpoint-token', variable: 'LLM_TOKEN')]) {
        sh 'llmrel run --config llmrel.yaml --baseline baseline/run.json --out run.json --junit llmrel-junit.xml'
      }
    }
    post { always { junit testResults: 'llmrel-junit.xml', allowEmptyResults: false; archiveArtifacts 'run.json' } }
  }
  ```
  `sh` fails the stage on a non-zero exit, so the gate is the exit code. `junit` adds UNSTABLE on top. If the JUnit file contains failures only for gate violations, the two signals agree. The `allowEmptyResults` parameter name is taken from the UI label "Allow empty results"; the plugin page does not spell out the pipeline parameter name.
- Since neither GitLab nor Jenkins uses reports to decide pass/fail, the CLI exit code is the only reliable cross-platform gate. JUnit is for visibility.

### Gaps
- No vendor doc addressed GPU runners, air-gapped model endpoints or proxy setups for LLM eval specifically.
- The GitLab API for "latest successful artifact on a ref" was not fetched.

## 6. Regression gating design: absolute thresholds vs stored baseline, flakiness handling, baseline storage

### Takeaway
Tools split into two approaches:
- **Absolute thresholds:** promptfoo `PROMPTFOO_PASS_RATE_THRESHOLD`, DeepEval metric thresholds, Giskard pass/fail.
- **Baseline comparison:** Braintrust (baseline experiment from git history, regression counts), DeepEval/Confident AI (official run on main), promptfoo Action (before/after shown to humans), GitLab MR widget (JUnit compared with the target branch).

None of the documented tools gates on a statistical significance test. They count regressions or compare pass rates, so a McNemar/Wilson gate is a real step up. For flakiness the tools offer repeats (promptfoo `--repeat`, DeepEval `-r`, Inspect epochs and retries), quarantine flags (DeepEval `flaky=True`), and retry of failed or infrastructure-errored items (promptfoo `--filter-failing`, Inspect retry attempts).

### Cited Findings
- **Absolute thresholds:** promptfoo `PROMPTFOO_PASS_RATE_THRESHOLD` (percentage, default 100) — [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/). The promptfoo CI docs' script fails below a 95% pass rate — [promptfoo CI/CD docs](https://www.promptfoo.dev/docs/integrations/ci-cd/).
- **Baseline by git history:** Braintrust selects the baseline from the branch's git history (needs `fetch-depth: 0`); otherwise it falls back to the project's latest experiment, "which may come from another branch". It exposes `score_regressions` counts, and you can gate on, for example, `> 5`. — [Braintrust: Run in CI](https://docs.braintrust.dev/evaluate/run-in-ci)
- **Baseline as a marked run:** DeepEval `--official` on the main branch. — [DeepEval CI/CD](https://deepeval.com/docs/evaluation-unit-testing-in-ci-cd)
- **Baseline as a re-run:** the promptfoo Action runs "a full before-vs-after evaluation of the edited prompts". — [promptfoo GitHub Action](https://www.promptfoo.dev/docs/integrations/github-action/)
- **Baseline as the target branch's JUnit:** GitLab's MR widget shows newly failed, existing and resolved failures against the target branch. — [GitLab unit test reports](https://docs.gitlab.com/ci/testing/unit_test_reports/)
- **Baseline stored in git:** Giskard commits generated suites as JSON and treats regeneration as a reviewed change. — [Giskard save & version suites](https://docs.giskard.ai/oss/scan/how-to/save-and-version-suites)
- **Flakiness:**
  - DeepEval `flaky=True`: failure becomes a warning but is still recorded — [DeepEval CI/CD](https://deepeval.com/docs/evaluation-unit-testing-in-ci-cd)
  - DeepEval `-r` repeats — [DeepEval flags](https://deepeval.com/docs/evaluation-flags-and-configs)
  - promptfoo `--repeat`, `--filter-failing`, `--filter-errors-only` — [promptfoo CLI](https://www.promptfoo.dev/docs/usage/command-line/)
  - Inspect automatic retries (10 attempts by default) and resume; reuse requires stable sample IDs — [Inspect eval sets](https://inspect.aisi.org.uk/eval-sets.html)
  - Giskard warns that LLM-judge verdicts flip between runs — [Giskard scan in CI](https://docs.giskard.ai/oss/scan/how-to/scan-in-ci)
- **Retry-aware JUnit:** mikepenz parses retries (`check_retries`, Surefire reruns). — [mikepenz/action-junit-report](https://github.com/mikepenz/action-junit-report)

### Inferences (recommended `llmrel` gating design)
- **Default gate = paired comparison against a baseline, not an absolute threshold.** Fail when the exact McNemar test on discordant pairs gives p < α (default α = 0.05, one-sided "candidate worse") **and** the effect is practically meaningful. The effect check is a minimum-effect tolerance band on the paired difference, e.g. the candidate's pass-rate drop > δ = 1–2 pp. That way a large N cannot fail CI on trivial drops.
  - An optional absolute floor (`--min-pass-rate`, using the Wilson lower bound) covers the "no baseline yet" first run.
- **Three outcomes, not two:**
  - **pass:** no significant regression.
  - **regression:** significant and above tolerance → non-zero exit.
  - **inconclusive:** too few discordant pairs for any test to detect δ (underpowered) → exit 0 by default, with a warning, an annotation and a JUnit `<skipped message="inconclusive: n_discordant=…">`. `--fail-on-inconclusive` turns it into a failure for strict pipelines.
- **Pairing requires stable item IDs.** Inspect needs stable IDs to reuse samples; Giskard versions its suites in git. `llmrel` should key items by a content hash or an explicit ID and refuse to compare (usage/config error) when the overlap between baseline and candidate items is below a threshold. It should also report unmatched items.
- **Baseline storage options, ranked for `llmrel`:**
  1. **Main-branch CI artifact.** Zero infrastructure. Expiry and retention depend on the platform.
  2. **Committed `baseline/run.json` in git.** Reviewable and reproducible, like Giskard's approach. Updated by an explicit command (`llmrel baseline update`) or an MR.
  3. **Re-running the baseline model in the same job.** This is promptfoo's before/after approach. It costs double, but it removes drift from endpoint or model changes between the stored run and now. This matters for internal endpoints whose weights can change silently.
  4. **A database or SaaS**, as with Braintrust and Confident AI. Out of scope for a standalone tool.
- **Repeats:** with `--repeat k`, collapse each item to a single binary outcome (majority vote or "pass@all") before McNemar, so pairs stay independent per item. Report per-item flip rates as a flakiness signal. Items whose outcome flips across repeats of the *same* model are candidates for quarantine.
- **Quarantine:** a list of item IDs or slices (in config or a committed file) that are run and reported but left out of the gate statistic. This is the DeepEval `flaky=True` idea at item level.
- **Retries:** retry only infrastructure errors (timeouts, 5xx), never semantic failures. Retrying semantic failures until they pass biases the test. If the infrastructure-error rate goes above a budget, exit with the "error" code rather than "regression".
- **Cache:** use cached responses only when the model, prompt and parameters match exactly. Record cache-hit counts in the output, so nobody mistakes a cache-replayed "candidate" for a fresh sample.

### Gaps
- No primary source compared statistical gating approaches (McNemar vs bootstrap vs thresholds) in CI products. The design recommendations above are mine, not documented practice.
- The tolerance-band defaults (δ, α) are judgment calls, not values from a source.

## 7. Exit code conventions and recommended `llmrel` conventions (exit codes, outputs, PR comments)

### Takeaway
The pytest convention is the most widely recognized for test runners: 0 pass, 1 failures, 2 interrupted, 3 internal error, 4 usage error, 5 no tests. promptfoo uses a separate code (100) for "tests failed" so that it doesn't collide with generic errors (1). For `llmrel`, I recommend following pytest's numbers exactly, so that CI authors' existing intuitions carry over and `1` means "the gate found a regression".

### Cited Findings
- pytest: 0 all passed; 1 some failed; 2 interrupted by user; 3 internal error; 4 command-line usage error; 5 no tests collected; 6 max warnings exceeded. — [pytest exit codes](https://docs.pytest.org/en/stable/reference/exit-codes.html)
- promptfoo: 100 on test failure or a pass rate below threshold (overridable via `PROMPTFOO_FAILED_TEST_EXIT_CODE`); 1 on other errors. — [promptfoo CLI docs](https://www.promptfoo.dev/docs/usage/command-line/)
- Braintrust `bt eval`: non-zero if any eval throws; a custom `Reporter` decides pass or fail. — [Braintrust: Run in CI](https://docs.braintrust.dev/evaluate/run-in-ci)
- GitLab, Jenkins (UNSTABLE only) and Azure (`failTaskOnFailedTests` defaults to false) do not fail a job from report contents by default. The process exit code is what gates. — [GitLab](https://docs.gitlab.com/ci/testing/unit_test_reports/), [Jenkins JUnit](https://plugins.jenkins.io/junit/), [Azure PublishTestResults@2](https://learn.microsoft.com/en-us/azure/devops/pipelines/tasks/reference/publish-test-results-v2)
- PR comment and summary channels:
  - the promptfoo Action posts a comment
  - Braintrust posts and updates one comment, which can be turned off with `comment: false`
  - mikepenz `comment: true` with `updateComment`
  - `GITHUB_STEP_SUMMARY` is limited to 1 MiB per step
  - — [promptfoo Action](https://www.promptfoo.dev/docs/integrations/github-action/), [Braintrust](https://docs.braintrust.dev/evaluate/run-in-ci), [mikepenz](https://github.com/mikepenz/action-junit-report), [GitHub workflow commands](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands)

### Inferences (concrete recommendations for `llmrel run`)
- **Exit codes**, mirroring pytest:

  | Code | Meaning |
  |---|---|
  | `0` | Gate passed: no significant regression. Also returned for inconclusive results unless `--fail-on-inconclusive` is set. |
  | `1` | Significant regression vs the baseline, or an absolute floor violated (`--min-pass-rate`). |
  | `2` | Interrupted (SIGINT). |
  | `3` | Runtime or infrastructure error: provider unreachable, infra-error rate over budget, judge failures. "Couldn't measure" must never pass silently as 0. |
  | `4` | Usage or config error: bad flags, missing baseline file, item-ID mismatch with the baseline beyond tolerance. |
  | `5` | Empty dataset or no comparable items. |

  - Document that `--exit-zero` (or `LLMREL_EXIT_ZERO=1`) forces 0 for report-only pipelines.
  - Note that Python's argparse uses 2 for usage errors by default. If the CLI uses argparse, map usage errors to 4 explicitly, or accept 2 and document it. (This argparse default is general knowledge and was not verified in this research.)
- **Outputs**, multiple at once, in the promptfoo `-o` style:
  - `--out run.json`: canonical, versioned schema with a `schema_version` field. It holds per-item outcomes keyed by stable ID, model and config fingerprints, and the stats (McNemar b/c discordant counts, exact p, Wilson CIs, δ, decision).
  - `--junit file.xml`: gate-level JUnit.
  - `--summary-md file.md`: a Markdown table to append to `$GITHUB_STEP_SUMMARY` or post as an MR/PR note. Keep it well under 64 KiB to stay under the dorny and comment limits; the GitHub summary hard limit is 1 MiB.
  - `--junit-items file.xml` (optional): per-item results for GitLab's newly-failed / existing view. Off by default.
  - SARIF is not recommended (no evidence of use in eval tools).
- **Gate-level JUnit shape**, proposed:
  ```xml
  <?xml version="1.0" encoding="UTF-8"?>
  <testsuites name="llmrel" tests="3" failures="1" errors="0" skipped="1" time="412.7">
    <testsuite name="llmrel.gate" tests="3" failures="1" errors="0" skipped="1"
               time="412.7" timestamp="2026-12-11T10:15:00Z" hostname="runner-01">
      <properties>
        <property name="llmrel.baseline" value="main@a1b2c3d run-2026-12-10"/>
        <property name="llmrel.candidate" value="mr-42@e4f5g6h"/>
        <property name="llmrel.alpha" value="0.05"/>
        <property name="llmrel.delta_pp" value="2.0"/>
      </properties>
      <testcase classname="llmrel.gate" name="overall" time="412.7">
        <failure type="SignificantRegression"
                 message="pass rate 81.2% -&gt; 76.9% (-4.3 pp, 95% CI ...); McNemar exact p=0.004 (b=31, c=12), n=500">
  Discordant pairs: 31 regressed, 12 improved. Top regressed items: q-0137, q-0412, ...
  Full results: run.json
        </failure>
        <system-out>baseline 406/500 (Wilson 95%: 77.6-84.4%); candidate 384/500 (...)</system-out>
      </testcase>
      <testcase classname="llmrel.gate.slice" name="slice=refusals" time="0">
        <skipped message="inconclusive: n_discordant=3, underpowered for delta=2pp"/>
      </testcase>
      <testcase classname="llmrel.gate.slice" name="slice=math" time="0"/>
    </testsuite>
  </testsuites>
  ```
  - Put the decisive numbers in `failure@message` (Azure shows it as the error message) and in the text (GitLab shows it).
  - Repeat the key numbers in testcase `system-out`, because GitLab ignores `properties`.
  - Use `error` (not `failure`) for gate checks that could not be computed because of infrastructure failure.
  - Keep names stable (`overall`, `slice=<name>`), unique, and under 512 characters.
- **Documented CI recipes to ship:**
  - GitHub Actions: run `llmrel`, then `mikepenz/action-junit-report@v6` or `dorny/test-reporter@v3` with `if: ${{ !cancelled() }}`, and `cat llmrel-summary.md >> "$GITHUB_STEP_SUMMARY"`.
  - GitLab: `artifacts: when: always` plus `reports: junit`.
  - Jenkins: `post { always { junit ... } }`.
  - Azure: `PublishTestResults@2` with `testResultsFormat: JUnit`. Leave `failTaskOnFailedTests: false` so the exit code stays the single source of truth.
  - Use the two-workflow `workflow_run` pattern for fork PRs on GitHub.

### Gaps
- Whether any widely used eval CLI already distinguishes "inconclusive/underpowered" in its exit status: I found none. The three-outcome design is a recommendation, not established practice.
- The argparse exit-code-2 default and SARIF applicability were not verified with sources in this research.
