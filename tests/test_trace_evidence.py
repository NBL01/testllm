import csv
import json
from io import StringIO

import pytest

from llm_reliability_analytics.models.domain import TestCase as Case, TestResult as Result
from llm_reliability_analytics.oracles.engine import evaluate_with_oracle
from llm_reliability_analytics.reporting.csv_export import export_failed_cases_csv
from llm_reliability_analytics.storage.duckdb_store import fetch_results_for_run, insert_batch_results
from llm_reliability_analytics.storage.trace_repository import fetch_traces_page


@pytest.fixture(autouse=True)
def isolated_db(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "evidence.duckdb"))


def result(**updates):
    values = dict(
        run_id="run", test_case_id="case", prompt="What is 2 + 2?",
        expected_answer="4", actual_answer="This requires more context.", oracle_type="exact_match",
        is_correct=False, score=0, latency_ms=0, category="math",
        oracle_details_json=json.dumps({"input_config": {}, "comparison_result": "no_match"}),
    )
    return Result(**(values | updates))


def test_published_answer_names_survive_storing_each_answer_once():
    insert_batch_results([result(actual_answer="  Paris!\n", normalized_output="paris")])
    dumped = fetch_results_for_run("run")[0].model_dump(mode="json")
    assert (dumped["actual_answer"], dumped["raw_output"]) == ("  Paris!\n", "  Paris!\n")
    assert [dumped[name] for name in ("normalized_output", "actual_answer_normalized", "normalized_answer")] == ["paris"] * 3
    assert Result.model_validate(dumped).model_dump(mode="json") == dumped
    trace = fetch_traces_page(run_id="run")[1][0]
    assert (trace["raw_output"], trace["normalized_output"]) == ("  Paris!\n", "paris")
    row = next(csv.DictReader(StringIO(export_failed_cases_csv("run"), newline="")))
    assert (row["actual_answer"], row["raw_output"], row["normalized_output"]) == ("  Paris!\n", "  Paris!\n", "paris")


def test_each_attempt_shows_its_own_expected_answer_and_config():
    insert_batch_results([result(), result(attempt_index=2, expected_answer="5",
                             oracle_details_json='{"input_config":{"strict_exact":true}}')])
    total, traces = fetch_traces_page(run_id="run", category="math", test_case_id="case")
    assert total == 2
    assert [trace["expected_answer"] for trace in traces] == ["4", "5"]
    assert traces[0]["oracle_details"]["comparison_result"] == "no_match"
    assert traces[0]["oracle_config"] == {}
    assert traces[1]["oracle_config"] == {"strict_exact": True}


@pytest.mark.parametrize("details", [None, "{}", "broken-json", "[]", '{"input_config":null}', '{"input_config":[]}'])
def test_missing_or_broken_config_reads_as_none(details):
    insert_batch_results([result(oracle_details_json=details)])
    _, traces = fetch_traces_page(run_id="run")
    assert traces[0]["oracle_config"] is None


def test_tied_timestamps_have_stable_attempt_order_and_pages():
    insert_batch_results([result(test_case_id=case, attempt_index=attempt)
             for case in ["z", "a"] for attempt in [2, 1]])
    _, traces = fetch_traces_page(run_id="run", max_rows=10)
    assert [(t["test_case_id"], t["attempt_index"]) for t in traces] == [
        ("a", 1), ("a", 2), ("z", 1), ("z", 2)]
    pages = [fetch_traces_page(run_id="run", max_rows=1, offset=i)[1][0] for i in range(4)]
    assert [t["trace_id"] for t in pages] == [t["trace_id"] for t in traces]


@pytest.mark.parametrize("actual", ["The answer is Paris", "Paris is wrong; London is correct"])
@pytest.mark.parametrize("metadata,passes", [({}, True), ({"strict_exact": True}, False),
    ({"strict_exact": True, "allow_substring_match": True}, True)])
def test_exact_match_strict_metadata_versus_default_lenient(metadata, passes, actual):
    evaluation = evaluate_with_oracle("exact_match", "Paris", actual, metadata)
    assert evaluation.is_correct is passes


def test_original_prompt_and_answer_are_not_normalized():
    insert_batch_results([result(prompt="  exact prompt\n", expected_answer="  original answer\n")])
    _, traces = fetch_traces_page(run_id="run")
    assert (traces[0]["prompt"], traces[0]["expected_answer"]) == ("  exact prompt\n", "  original answer\n")


def test_run_and_failure_filters_are_attempt_scoped():
    insert_batch_results([result(), result(run_id="other", expected_answer="other truth"),
             result(attempt_index=2, is_correct=True, expected_answer="passing truth")])
    total, traces = fetch_traces_page(run_id="run", only_failed=True)
    assert total == 1
    assert traces[0]["expected_answer"] == "4"
    total, _ = fetch_traces_page(run_id="run", only_failed=False)
    assert total == 2


@pytest.mark.parametrize("oracle", ["exact_match", "semantic_match", "custom"])
def test_scoring_stores_the_original_oracle_alias_and_config(oracle):
    from llm_reliability_analytics.workflow.service import score_results_with_oracles

    original = Case(id="case", category="math", difficulty="easy", prompt="2 + 2?",
                    expected_answer="4", oracle_type=oracle, metadata={"strict_exact": True})
    failed = result()
    score_results_with_oracles([original], [failed])
    insert_batch_results([failed])
    _, traces = fetch_traces_page(run_id="run")
    assert traces[0]["oracle_type"] == oracle
    assert traces[0]["oracle_config"] == json.loads(failed.oracle_details_json)["input_config"]
    assert traces[0]["oracle_config"]["strict_exact"] is True
