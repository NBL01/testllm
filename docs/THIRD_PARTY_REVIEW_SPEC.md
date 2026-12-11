# Third-Party Review Implementation Spec

This specification translates the actionable recommendations from the third-party MVP review into concrete, bounded engineering deliverables.

## Goals & Scope

Address the five highest-value gaps identified in the review without rewriting the architecture or breaking loopback-only trust boundaries:

1. **Noise-aware comparison** — statistical uncertainty on pass rates and paired case flips so comparisons distinguish real changes from noise.
2. **Easier first run** — user-facing dataset/grader documentation, one-click "Create and Run", and consistency-friendly defaults (`repeat_count = 3` with temperature guidance).
3. **Incremental attempt persistence** — save each scored attempt and trace to DuckDB as it completes so crashes or `kill -9` never discard completed work.
4. **Curated realistic dataset & realistic mock baseline** — one curated, realistic evaluation dataset and a mock baseline that mostly passes (~85–90%) so first-run demos reflect real behavior.
5. **Housekeeping** — refresh stale validation docs, remove duplicate weekly reports, simplify the UI queue flow, split dev dependencies, and rename `semantic_similarity` to `word_overlap` (with backward-compatible alias).

Out of scope for this pass (explicitly deferred in the review's "Later" list): system prompt templates, token/cost reporting UI, model-graded scoring, parallel provider calls, authentication/login.

---

## Workstream 1: Noise-Aware Comparison

- **Backend statistics (`src/llm_reliability_analytics/analytics/reliability.py`, `src/llm_reliability_analytics/api/internal.py`)**:
  - Compute 95% Wilson score confidence intervals (`pass_rate_ci_low`, `pass_rate_ci_high`) for each run's `accuracy` / pass rate (using `total_cases` / `total_attempts` denominator).
  - Compute a paired significance test on per-case flips in `compare_runs`:
    - Count discordant case flips: `improved_count` (baseline failed -> candidate passed) and `regressed_count` (baseline passed -> candidate failed).
    - Compute exact two-sided McNemar's test p-value (exact binomial test with $p = 0.5$ on `min(improved, regressed)` out of `n = improved + regressed`; `p_value = 1.0` when `n == 0`).
    - Classify comparison verdict: `"improved"` if `p_value < 0.05` and `improved > regressed`; `"regressed"` if `p_value < 0.05` and `regressed > improved`; `"within_noise"` otherwise.
    - Expose `statistical_significance` object in the comparison API response with `method: "mcnemar_exact"`, `p_value`, `discordant_pairs`, `improved_cases`, `regressed_cases`, `alpha: 0.05`, `is_significant`, and `verdict`.
- **Client UI (`client-app/lib/types.ts`, `client-app/lib/format.ts`, `client-app/app/compare/page.tsx`, `client-app/app/globals.css`)**:
  - Display 95% Wilson CI alongside pass rate values (e.g., `85.0% (64%–95%)`).
  - For pass-rate delta, when `statistical_significance.verdict === "within_noise"`, render a neutral **"Within noise"** label/badge instead of green/red coloring.
  - Display a concise statistical summary line above the regressions/improvements lists (e.g., discordant flips, McNemar exact p-value, and verdict).

## Workstream 2: Incremental Attempt Persistence

- **Execution & storage (`src/llm_reliability_analytics/workflow/service.py`, `src/llm_reliability_analytics/runner/test_runner.py`, `src/llm_reliability_analytics/storage/duckdb_store.py`, `src/llm_reliability_analytics/storage/trace_repository.py`)**:
  - Score and persist each attempt's `TestResult` and trace record to DuckDB as soon as that attempt finishes (inside the attempt lifecycle), rather than waiting until `runner.run(...)` completes all cases.
  - Ensure `insert_batch_results` / single-attempt insert does not duplicate rows when the run finishes, aborts, or cancels.
  - Preserve existing `_finalize_run(run.id)` behavior, `RunAborted` handling, latency source tagging, and `on_attempt` progress callback semantics.
  - Verify via unit test that attempts are already readable in DuckDB mid-run (inside `on_attempt`) and survive an abrupt exception before run completion.

## Workstream 3: Curated Realistic Dataset & Mock Baseline

- **Curated dataset (`data/raw/curated_realistic_v1.jsonl`, `src/llm_reliability_analytics/workflow/evaluation_job_options.py`)**:
  - Create `data/raw/curated_realistic_v1.jsonl` with 30 curated, realistic evaluation cases spanning `factual_qa`, `information_extraction`, `format_constrained_json`, `numeric_reasoning`, `classification`, `instruction_following`, and `safety_refusal`.
  - Use realistic prompts and appropriate oracles (`exact_match`, `contains_keywords`, `numeric_tolerance`, `json_schema`, `regex_match`, `word_overlap`) without copy-the-JSON-literal prompts or template grammar typos.
  - Register `curated_realistic_v1.jsonl` in `evaluation_job_options.py` as the first/featured bundled dataset.
- **Mock baseline (`src/llm_reliability_analytics/runner/mock_client.py`)**:
  - Upgrade `MockLLMClient` so the default deterministic mock baseline achieves a realistic ~85–90% pass rate on `curated_realistic_v1.jsonl` and `sample_test_cases.jsonl`, while keeping a few deterministic, realistic failures for inspection and preserving existing unit-test contracts.

## Workstream 4: Easier First Run & User-Facing Docs

- **README (`README.md`)**:
  - Lead with a concise overview, quickstart, and core value proposition before deep audit/implementation notes.
  - Add a complete **Dataset Format & Grader Reference** section documenting the JSONL/CSV row schema (`id`, `prompt`, `expected_answer`, `category`, `difficulty`, `oracle_type`, `metadata`), all grader types, and options (`strict_output`, `tolerance`, `keywords`, `||` alternatives, `allow_substring_match`).
- **Job creation & queue UX (`client-app/app/jobs/new/page.tsx`, `client-app/app/jobs/page.tsx`, `client-app/app/jobs/[jobId]/page.tsx`)**:
  - Add a primary **"Create and Run"** button on `/jobs/new` that creates the job and immediately starts execution, redirecting to `/jobs/<jobId>` (keep "Create Draft" as a secondary action).
  - Default `repeat_count` to `3` on `/jobs/new` and add a concise helper note explaining that `repeat_count >= 2` with `temperature > 0` is needed for meaningful `pass^k` consistency variance (at `temperature = 0`, repeated attempts are nearly identical).
  - Simplify the two-queue UI: remove separate "Queue" / "Run Queued Jobs" controls from the primary job UI so a single local user only sees one direct run flow (retain backend queue API endpoints for backward compatibility).

## Workstream 5: Housekeeping & Oracle Rename

- **Validation doc (`docs/MVP_RELEASE_VALIDATION.md`)**:
  - Update stale sections that still describe the removed composite score as "demoted" or "labeled" so the doc reflects its actual removal.
- **Duplicate reports**:
  - Delete `weekly_progress_ru.docx`, `docs/weekly_progress_ru.docx`, and `docs/weekly_progress_ru.txt` (retain `docs/weekly_progress_ru.md`).
- **Dependency split (`requirements.txt`, `requirements-dev.txt`, CI workflow if applicable)**:
  - Move `pytest` and `matplotlib` out of `requirements.txt` into `requirements-dev.txt` (`-r requirements.txt` plus dev/test deps), and update CI workflow(s) to install `requirements-dev.txt`.
- **Grader rename (`src/llm_reliability_analytics/oracles/engine.py`, `src/llm_reliability_analytics/models/domain.py`, `src/llm_reliability_analytics/workflow/service.py`)**:
  - Rename `semantic_similarity` to `word_overlap` across the oracle engine and domain model, while accepting `"semantic_similarity"` and `"semantic_match"` as backward-compatible aliases when evaluating or loading legacy datasets/rows.

## Verification Strategy

Per user instructions, no intermediate test runs during implementation. After all five workstreams are complete, run a single end-to-end verification pass covering:
1. Python test suite (`pytest`)
2. Client TypeScript check (`tsc --noEmit`) & unit tests
3. Client Playwright E2E suite
