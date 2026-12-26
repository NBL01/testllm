"""API endpoints for the connections saved in the app; no answer ever holds a saved key."""

from fastapi import APIRouter, HTTPException

from llm_reliability_analytics.workflow.connections import Connection, ConnectionSave, list_connections, remove_connection, save_connection

router = APIRouter(prefix="/connections")


@router.get("", response_model=list[Connection])
def list_connections_endpoint() -> list[Connection]:
    return list_connections()


@router.post("", response_model=Connection, status_code=201)
def save_connection_endpoint(request: ConnectionSave) -> Connection:
    try:
        return save_connection(request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{target_id}", status_code=204)
def delete_connection_endpoint(target_id: str) -> None:
    if not remove_connection(target_id):
        raise HTTPException(status_code=404, detail=f"No saved connection is named {target_id}.")
