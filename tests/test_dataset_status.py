"""Dataset `status` filtering and the dataset fingerprint staying stable for rows without it."""

import json
from pathlib import Path

import pytest

from llm_reliability_analytics.models.domain import TestCase as Case
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate
from llm_reliability_analytics.workflow.evaluation_jobs import EmptyDatasetError, create_job

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"


@pytest.fixture(autouse=True)
def isolated_db(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "status.duckdb"))


def row(case_id: str, **extra) -> dict:
    return {"id": case_id, "category": "qa", "difficulty": "easy", "prompt": "p", "expected_answer": "a",
            "oracle_type": "exact_match", **extra}


def job_from(tmp_path: Path, rows: list[dict], **payload):
    path = tmp_path / "cases.jsonl"
    path.write_text("\n".join(json.dumps(item) for item in rows))
    return create_job(EvaluationJobCreate(input_path=str(path), **payload))


@pytest.mark.parametrize("name, sha, count", [
    ("curated_realistic_v1.jsonl", "8a2efd6fbce19022052113e0348bbc50ef0dabae16ddee644f76a24092077329", 30),
    ("sample_test_cases.jsonl", "a5a0e9b2c365919e1bb01955d8fe815e19e59a554600836dbda289a56360898b", 20),
])
def test_bundled_dataset_fingerprints_are_frozen(name, sha, count):
    job = create_job(EvaluationJobCreate(input_path=str(RAW / name)))
    assert job.dataset_sha256 == sha and len(job.dataset_snapshot) == count


def test_none_values_inside_metadata_keep_their_hash():
    case = Case(id="x", category="c", difficulty="easy", prompt="p", expected_answer="a",
                    oracle_type="exact_match", metadata={"k": None})
    legacy = {key: value for key, value in case.model_dump(mode="json").items() if key not in {"status", "provenance"}}
    assert case.model_dump(mode="json", exclude_none=True) == legacy


def test_draft_and_archived_are_excluded_and_legacy_rows_are_kept(tmp_path):
    rows = [row("legacy"), row("ok", status="approved"), row("d", status="draft"), row("a", status="archived")]
    job = job_from(tmp_path, rows)
    assert [case["id"] for case in job.dataset_snapshot] == ["legacy", "ok"]
    assert "status" not in job.dataset_snapshot[0] and job.dataset_snapshot[1]["status"] == "approved"


def test_limit_applies_after_the_status_filter(tmp_path):
    rows = [row("d", status="draft"), row("one"), row("two")]
    assert [c["id"] for c in job_from(tmp_path, rows, limit=1).dataset_snapshot] == ["one"]


def test_all_draft_file_is_an_empty_dataset(tmp_path):
    with pytest.raises(EmptyDatasetError):
        job_from(tmp_path, [row("d", status="draft")])


def test_csv_empty_status_cell_is_a_legacy_row(tmp_path):
    path = tmp_path / "cases.csv"
    path.write_text("id,category,difficulty,prompt,expected_answer,oracle_type,status\n"
                    "a,qa,easy,p,x,exact_match,\nb,qa,easy,p,x,exact_match,draft\n")
    job = create_job(EvaluationJobCreate(input_path=str(path)))
    assert [case["id"] for case in job.dataset_snapshot] == ["a"]
