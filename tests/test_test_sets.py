"""Test sets kept in the app: versions, what is refused, and that a job uses exactly the version it names."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.main import app
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate
from llm_reliability_analytics.storage.test_set_repository import add_test_set_version, parse_set_path, set_path
from llm_reliability_analytics.workflow.evaluation_jobs import create_job, get_job, run_job
from support import RAW, isolated  # noqa: F401 - isolated is an autouse fixture

client = TestClient(app, base_url="http://localhost")


def case(case_id: str = "a", **fields) -> dict:
    return {"id": case_id, "category": "math", "prompt": f"What is 2+2? ({case_id})",
            "expected_answer": "4", "oracle_type": "exact_match", **fields}


def save(name: str = "Support", status: int = 201, **body) -> dict:
    response = client.post("/test-sets", json={"name": name, **body})
    assert response.status_code == status, response.text
    return response.json()


def refused(status: int = 400, **body) -> str:
    return save(status=status, **body)["detail"]


def job(input_path: str, **extra):
    return create_job(EvaluationJobCreate(input_path=input_path, provider="mock", model_name="mock-baseline", model_version="1", **extra))


def test_every_save_is_a_new_version_and_old_ones_stay():
    first = save(cases=[case()], note="start")
    assert (first["version"], first["case_count"], first["input_path"]) == (1, 1, "set:Support@1")
    second = save(based_on=1, cases=[case(), case("b")], note="one more")
    assert (second["version"], second["case_count"]) == (2, 2)

    latest = client.get("/test-sets/Support").json()
    assert [row["id"] for row in latest["cases"]] == ["a", "b"] and latest["cases"][0]["dataset_version"] == "Support v2"
    assert [(item["version"], item["note"]) for item in latest["versions"]] == [(2, "one more"), (1, "start")]
    assert [row["id"] for row in client.get("/test-sets/Support", params={"version": 1}).json()["cases"]] == ["a"]
    assert [(item["name"], item["version"]) for item in client.get("/test-sets").json()] == [("Support", 2)]


def test_a_newer_version_is_never_overwritten():
    save(cases=[case()])
    assert "already exists" in refused(409, cases=[case("b")])
    save(based_on=1, cases=[case("b")])
    assert "Version 2 of Support was saved after you opened version 1" in refused(409, based_on=1, cases=[case("c")])
    assert "Nothing changed since version 2" in refused(based_on=2, cases=[case("b")])


def test_two_people_saving_at_once_get_one_version_and_one_conflict():
    save(cases=[case()])
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda i: client.post("/test-sets", json={"name": "Support", "based_on": 1, "cases": [case(f"n{i}")]}).status_code, range(6)))
    assert sorted(codes) == [201] + [409] * 5
    assert add_test_set_version("Support", 2, [], "") is False


@pytest.mark.parametrize("name", ["Поддержка 2", "Қазақ тілі", "a", "v1.2 (new)"])
def test_names_in_any_language(name):
    path = save(name=name, cases=[case()])["input_path"]
    assert parse_set_path(path) == (name, 1) and set_path(name, 1) == path
    assert client.get(f"/test-sets/{name}").json()["name"] == name
    assert len(job(path).dataset_snapshot) == 1


@pytest.mark.parametrize("name", ["", " ", "a/b", "a@2", "../x", "a\nb", "x" * 81])
def test_names_that_would_break_an_address_are_refused(name):
    save(name=name, status=422, cases=[case()])


@pytest.mark.parametrize("body", [{}, {"cases": [], "content": "x"}, {"content": "x", "format": "xlsx"}, {"cases": [], "surprise": 1}])
def test_exactly_one_source_is_needed(body):
    save(status=422, **body)


@pytest.mark.parametrize("cases, message", [
    ([], "no test cases"),
    ([case(), case()], "duplicate"),
    ([case(oracle_type="magic")], "Line 1 (id a): oracle_type"),
    ([case(prompt="  ")], "no question: a"),
    ([case(category="")], "no category: a"),
    ([case(oracle_type="numeric_tolerance", expected_answer="ten")], "a: numeric_tolerance needs a number"),
    ([case(oracle_type="regex_match", expected_answer="(")], "a: "),
    ([case(oracle_type="json_schema", metadata={})], "a: "),
])
def test_cases_that_cannot_be_graded_are_refused_when_saved(cases, message):
    assert message in refused(cases=cases)
    assert client.get("/test-sets").json() == []


def test_drafts_are_kept_but_do_not_run_and_their_rule_may_be_unfinished():
    path = save(cases=[case(), case("b", status="draft", oracle_type="regex_match", expected_answer="(")])["input_path"]
    assert [row["id"] for row in job(path).dataset_snapshot] == ["a"]


HEADER = "id,category,prompt,expected_answer,oracle_type"


@pytest.mark.parametrize("content, kind", [
    (json.dumps(case(prompt="Сколько?"), ensure_ascii=False) + "\n\n", "jsonl"),
    ("\ufeff" + json.dumps(case(prompt="Сколько?"), ensure_ascii=False), "jsonl"),
    (f"{HEADER}\r\na,math,Сколько?,4,exact_match\r\n", "csv"),
    (f"\ufeff{HEADER}\na,math,Сколько?,4,exact_match\n".replace(",", ";"), "csv"),
])
def test_uploaded_files(content, kind):
    save(content=content, format=kind)
    row = client.get("/test-sets/Support").json()["cases"][0]
    assert (row["id"], row["prompt"], row["expected_answer"]) == ("a", "Сколько?", "4")


def test_an_upload_in_another_encoding_or_with_a_bad_row_says_what_to_do():
    assert "CSV UTF-8" in refused(content=f"{HEADER}\na,math,\ufffd\ufffd,4,exact_match\n", format="csv")
    assert "Line 2" in refused(content=json.dumps(case()) + "\n{broken\n")


def test_copy_of_a_built_in_set_and_of_another_version():
    copied = save(input_path=str(RAW / "sample_test_cases.jsonl"))
    assert copied["case_count"] == len(job(str(RAW / "sample_test_cases.jsonl")).dataset_snapshot)
    assert save(name="Copy", input_path=copied["input_path"])["case_count"] == copied["case_count"]
    assert "not found" in refused(name="Other", input_path="set:Support@9")
    assert "not found" in refused(name="Other", input_path="missing.jsonl").lower()


def test_a_job_runs_exactly_the_version_it_names():
    path = save(cases=[case()])["input_path"]
    save(based_on=1, cases=[case(), case("b")])
    made = job(path)
    assert (made.input_path, len(made.dataset_snapshot), made.dataset_version) == (path, 1, "Support v1")
    run_job(made.job_id)
    assert get_job(made.job_id).status == "completed"
    for missing in ("set:Support@7", "set:Support", "set:@1", "set:None@1"):
        response = client.post("/evaluation-jobs", json={"input_path": missing, "provider": "mock", "model_name": "mock-baseline", "model_version": "1"})
        assert response.status_code == 400 and "not found" in response.json()["detail"].lower(), response.text


def test_corrected_rules_of_a_job_go_back_into_its_set():
    path = save(cases=[case(), case("b"), case("c")])["input_path"]
    made = job(path, limit=2)
    run_job(made.job_id)
    edit = {"test_case_id": "a", "oracle_type": "regex_match", "expected_answer": "four", "metadata": {}}
    fixed = client.post(f"/evaluation-jobs/{made.job_id}/regrade", json={"save": True, "edits": [edit]}).json()["job"]

    saved = save(based_on=1, job_id=fixed["job_id"], note="rule of a")
    rows = client.get("/test-sets/Support").json()["cases"]
    assert saved["case_count"] == 3 and [(row["oracle_type"], row["expected_answer"]) for row in rows] == [("regex_match", "four"), ("exact_match", "4"), ("exact_match", "4")]
    assert save(name="From job", job_id=fixed["job_id"])["case_count"] == 2

    save(based_on=2, cases=[case(prompt="Another question")])
    assert "question changed since this job ran" in refused(based_on=3, job_id=fixed["job_id"])
    assert "did not use the test set From job" in refused(name="From job", based_on=1, job_id=fixed["job_id"])
    assert "not found" in refused(404, name="New", job_id="missing").lower()


def test_sets_are_offered_for_a_new_job_and_unknown_ones_are_not_found():
    save(cases=[case()])
    first = client.get("/evaluation-jobs/options").json()["datasets"][0]
    assert (first["id"], first["label"], first["input_path"], first["dataset_version"]) == ("set:Support", "Support · v1", "set:Support@1", "Support v1")
    assert client.get("/test-sets/Nope").status_code == 404
    assert client.get("/test-sets/Support", params={"version": 5}).status_code == 404
