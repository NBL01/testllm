from __future__ import annotations

import duckdb

from llm_reliability_analytics.models.domain import TestCase as DomainTestCase
from llm_reliability_analytics.workflow import service


def test_run_attempts_do_not_bloat_the_database_file(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "size.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    cases = [
        DomainTestCase(id=f"case-{i}", category="math", difficulty="easy", prompt=f"What is {i} + {i}?",
                       expected_answer=str(2 * i), oracle_type="exact_match", metadata={})
        for i in range(3)
    ]

    service.run_batch_workflow(input_path="inline://size", run_name="size-check", prepared_cases=cases,
                               provider="mock", run_mode="mock", repeats_per_case=10)

    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        attempts = conn.execute("SELECT COUNT(*) FROM test_results").fetchone()[0]
        used_blocks = conn.execute("SELECT used_blocks FROM pragma_database_size()").fetchone()[0]
    finally:
        conn.close()
    assert attempts == 30
    # 30 attempts: ~10 blocks (256 KiB each) on DuckDB 1.5.x, ~71 on 1.4.x, which leaks index blocks on every reopen.
    assert used_blocks < 40, f"{used_blocks} blocks on duckdb {duckdb.__version__}; install requirements.lock (>=1.5)"
