"""API endpoints for the test sets kept in the app."""

from fastapi import APIRouter, HTTPException, Query

from llm_reliability_analytics.workflow.evaluation_jobs import EvaluationJobNotFoundError, check_requested_path
from llm_reliability_analytics.workflow.test_sets import (
    TestSet,
    TestSetConflictError,
    TestSetDetail,
    TestSetNotFoundError,
    TestSetSave,
    get_test_set_detail,
    list_test_sets,
    save_test_set,
)

router = APIRouter(prefix="/test-sets")


@router.get("", response_model=list[TestSet])
def list_test_sets_endpoint() -> list[TestSet]:
    return list_test_sets()


@router.get("/{name}", response_model=TestSetDetail)
def get_test_set_endpoint(name: str, version: int | None = Query(default=None, ge=1)) -> TestSetDetail:
    try:
        return get_test_set_detail(name, version)
    except TestSetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("", response_model=TestSet, status_code=201)
def save_test_set_endpoint(request: TestSetSave) -> TestSet:
    try:
        check_requested_path(request.input_path)
        return save_test_set(request)
    except EvaluationJobNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TestSetConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
