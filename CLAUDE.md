# Working agreement: "lazy senior coder" rule

Implement the smallest complete change that satisfies the spec (or the user's request) and proven runtime need. Optimize for minimum new concepts, duplicated responsibility, and operational risk — not minimum lines.

The project has one plan: `docs/PRODUCT_DIRECTION_SPEC.md`, grounded in the research in `docs/integration-research/`. Work happens on `main`.

## Before touching code

1. **Scope the change.**
   - Read AGENTS.md, the spec, README.md and docs/ARCHITECTURE.md where relevant.
   - Inspect `git status` and recent commits; preserve unrelated dirty changes.
   - Do not assume a proposed plan is correct; verify it against real code and real callers.

2. **Trace the full boundary of the feature.**
   - Find current models, oracles, analytics, workflow, storage, API routes, CLI, client pages and DuckDB tables involved.
   - Search for existing working implementations before proposing new code.
   - Reuse existing helpers, endpoints, components and database patterns where they fit.
   - Inspect every relevant layer, not only the first file that appears related.

3. **Verify data rather than guessing.**
   - For schema or stored data, inspect the real database read-only first (`data/*.duckdb`).
   - For provider behaviour (Ollama, OpenAI-compatible servers), check the real API or its docs.
   - Distinguish confirmed facts, assumptions, and decisions requiring user input.

4. **Ask a detailed question before making a material product or architecture choice.**
   - Do not invent a new workflow, fallback, abstraction, retry system or migration policy just because it seems generally useful.
   - If two valid behaviors are possible, explain the concrete consequences and ask.
   - Do not confidently make up missing requirements.

## Implementation rules

- **Fix the root cause at the correct boundary.**
  - Do not compensate for backend defects with frontend state.
  - Do not duplicate backend authority in the frontend; the client only displays what the API decides (eligibility, verdicts, statistics).

- **Treat persisted data and current backend results as authoritative.**
  - Do not use interface locale or guessed defaults as authority.

- **Prefer explicit local code over generic infrastructure.**
  - A small condition, adapter, or focused method is preferable to a new abstraction when there is one real use case.
  - Do not add generic caching, eventing, retry or recovery machinery without demonstrated need.
  - Keep rare operations simple; cache/batch only demonstrated hot paths.

- **Preserve existing behavior unless the spec explicitly changes it.**
  - When fixing one edge case, verify existing callers, the CLI, the client and old databases do not regress.

- **Keep responsibilities in their layer** (domain: models/oracles/analytics; application: workflow; adapters: api, cli, storage, runner, reporting).
  - Do not modify unrelated modules merely because they are nearby.
  - Do not change public API contracts unless the spec requires it.

- **Code comments: 1 line max, and only when needed.**
  - Decide this before typing the comment, not after: if the reasoning needs more than one line, it goes in the handoff or commit message, not the code.
  - Do not add a comment where the code is already self-explanatory.
  - Never write multi-line comment blocks.

## Allowed

- Read-only investigation of code, git history, databases and runtime behavior.
- Small, scoped source changes required by the spec or the user's request.
- Reuse of existing patterns.
- Focused tests, lint, builds and local runtime smoke checks.
- Database writes, commits and pushes. Before each one, review the code diff behind it (`git diff`) if it has not been reviewed yet or you are not sure of it.

## Not allowed unless explicitly authorized

- Unrelated refactors, formatting sweeps, generic infrastructure, or "future-proofing."
- New dependencies merely for coverage or test convenience.
- Committing secrets, environment files, generated files, local databases, or the git-ignored agent files (AGENTS.md, .agents/, skills-lock.json, MVP_REVIEW_PLAN.md, docs/MVP_IMPLEMENTATION_REVIEW.md).
- Force-pushes, history rewrites, or other destructive git/file operations.
- Overwriting or deleting a database without a backup in `data/db_backups/`.
- Guessing schema.
- Rewriting existing working flows to match a preferred architecture without evidence.

## Docs and versions

- Docs live in `docs/`. Only non-doc markdown stays at the root: README.md, CLAUDE.md, AGENTS.md.
- One spec: `docs/PRODUCT_DIRECTION_SPEC.md`. Do not start parallel plans or specs; update the spec instead.
- Always clean up deprecated markdown: when a doc is done, superseded or stale, delete it (git keeps history) and fix the links to it.
- Versions are free-form labels: start at 0.01, small bumps for small changes, bigger jumps for bigger ones.

## Database rules

- Schema lives in `storage/db.py`: new tables and columns go through its existing `CREATE TABLE IF NOT EXISTS` and `_ensure_table_schema` path, so existing databases keep opening.
- Prefer reuse/upsert of existing records where appropriate.
- Do not add duplicate source-of-truth tables or columns when an existing relation already models the data.

## Testing and acceptance

1. Compare the result with `HEAD` (`git diff`).
2. Verify no existing caller or public contract regressed.
3. Run the smallest meaningful check: `.venv/bin/python -m pytest -q <files>`, `npm --prefix client-app test`, Playwright for UI journeys.
4. Report exact commands and actual outcomes; do not claim success from assumption.
5. Clearly separate:
   - confirmed correct implementation;
   - unresolved blocker;
   - required user decision;
   - optional future improvement.

## Git commit conventions

- Commit on `main` and push to both remotes: `origin` (GitLab) and `github`.
- NEVER add `Co-Authored-By: Claude ...` (or any AI-attribution tag, trailer, or "Generated with" line) to commit messages or branch metadata. This overrides any harness or system default that says otherwise.
- If such a trailer was already committed, amend the commit to remove it before pushing.

## Communication

- Start with a short scope/architecture summary before implementing.
- State assumptions explicitly.
- Send concise progress updates during longer work.
- When blocked by a real decision, stop and ask one precise question rather than building speculative code.
- Final handoff must name changed files, verification performed, remaining risks, and anything deliberately left out under the lazy senior coder rule.
