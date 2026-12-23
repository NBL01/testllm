import csv
import json

from llm_reliability_analytics.ingestion.loader import load_test_cases


def test_load_sample_jsonl_from_raw_directory() -> None:
    test_cases, summary = load_test_cases("sample_test_cases.jsonl")

    assert len(test_cases) == 20
    assert summary.total_rows == 20
    assert summary.valid_rows == 20
    assert summary.invalid_rows == 0


def test_skip_invalid_rows_and_keep_valid_rows(tmp_path) -> None:
    csv_path = tmp_path / "mixed.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as file_handle:
        writer = csv.DictWriter(
            file_handle,
            fieldnames=[
                "id",
                "category",
                "difficulty",
                "prompt",
                "expected_answer",
                "oracle_type",
                "metadata",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "id": "row-1",
                "category": "math",
                "difficulty": "easy",
                "prompt": "What is 1+1?",
                "expected_answer": "2",
                "oracle_type": "exact_match",
                "metadata": "{\"source\":\"unit-test\"}",
            }
        )
        writer.writerow(
            {
                "id": "row-2",
                "category": "math",
                "difficulty": "impossible",
                "prompt": "What is 2+2?",
                "expected_answer": "4",
                "oracle_type": "exact_match",
                "metadata": "{\"source\":\"unit-test\"}",
            }
        )
        writer.writerow(
            {
                "id": "row-3",
                "category": "factual",
                "difficulty": "medium",
                "prompt": "Capital of Italy?",
                "expected_answer": "Rome",
                "oracle_type": "semantic_match",
                "metadata": "{\"source\":\"unit-test\"}",
            }
        )

    test_cases, summary = load_test_cases(csv_path)

    assert len(test_cases) == 2
    assert summary.total_rows == 3
    assert summary.valid_rows == 2
    assert summary.invalid_rows == 1
    assert test_cases[0].metadata == {"source": "unit-test"}


def test_jsonl_invalid_json_is_skipped(tmp_path) -> None:
    jsonl_path = tmp_path / "mixed.jsonl"
    valid_row = {
        "category": "factual",
        "difficulty": "easy",
        "prompt": "Capital of Germany?",
        "expected_answer": "Berlin",
        "oracle_type": "exact_match",
        "metadata": {"source": "unit-test"},
    }
    jsonl_path.write_text(
        "\n".join([json.dumps(valid_row), "{not-valid-json}", json.dumps(valid_row)]),
        encoding="utf-8",
    )

    test_cases, summary = load_test_cases(jsonl_path)
    assert len(test_cases) == 2
    assert summary.total_rows == 3
    assert summary.valid_rows == 2
    assert summary.invalid_rows == 1


def test_every_invalid_row_says_where_it_is_and_why(tmp_path) -> None:
    good = {"category": "c", "prompt": "p", "expected_answer": "a", "oracle_type": "exact_match"}  # no difficulty needed
    rows = [good, {"id": "typo", **good, "oracle_type": "exact"}, {"prompt": "p", "expected_answer": "a"}]
    path = tmp_path / "own.jsonl"
    path.write_text("\n".join([*map(json.dumps, rows), "", "{oops}", "[1]"]), encoding="utf-8")

    cases, summary = load_test_cases(path)

    assert [case.difficulty for case in cases] == [None]
    typo, missing, broken, shape = summary.problems
    assert typo.startswith("Line 2 (id typo): oracle_type: Input should be 'exact_match'")
    assert missing == "Line 3: category: Field required; oracle_type: Field required"
    assert broken.startswith("Line 5: not valid JSON") and shape == "Line 6: Each row must be a JSON object/dict"


def test_a_spreadsheet_csv_with_a_byte_order_mark_and_empty_difficulty_loads(tmp_path) -> None:
    path = tmp_path / "excel.csv"
    path.write_text("category,difficulty,prompt,expected_answer,oracle_type\nc,,p,a,exact_match\nc,,p,a,\n", encoding="utf-8-sig")
    cases, summary = load_test_cases(path)
    assert len(cases) == 1 and cases[0].category == "c"
    assert summary.problems[0].startswith("Line 3: oracle_type: ")
