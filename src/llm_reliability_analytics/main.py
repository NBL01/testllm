from contextlib import asynccontextmanager, contextmanager
import fcntl
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from llm_reliability_analytics.api.routes import router
from llm_reliability_analytics.api.connections import router as connections_router
from llm_reliability_analytics.api.internal import router as internal_router
from llm_reliability_analytics.api.test_sets import router as test_sets_router
from llm_reliability_analytics.api.local_only import ALLOWED_HOSTS_ENV, LOCAL_HOSTS, LocalOnly
from llm_reliability_analytics.storage.duckdb_store import initialize_storage_schema
from llm_reliability_analytics.storage.db import get_db_path
from llm_reliability_analytics.workflow.evaluation_jobs import recorder_app, recover_interrupted_jobs, stop_worker, telemetry_app


@contextmanager
def api_database_owner():
    """Hold ownership across connections, before startup recovery can change jobs."""
    path = get_db_path().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + ".api.lock").open("a+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Run only one FastAPI worker per database; another API owns this database.") from exc
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@asynccontextmanager
async def lifespan(_: FastAPI):
    with api_database_owner():
        initialize_storage_schema()
        recover_interrupted_jobs()
        try:
            yield
        finally:
            # Finish (or stop) the in-flight run while this process still owns the database.
            stop_worker()


def _listed(variable: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(variable, default).split(",") if item.strip()]


# The interactive docs pages load their scripts from the internet, so only /openapi.json is served.
app = FastAPI(title="LLM Reliability Analytics", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None)

allowed_origins = _listed("LLM_RELIABILITY_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(LocalOnly, hosts=LOCAL_HOSTS | set(_listed(ALLOWED_HOSTS_ENV)), origins=allowed_origins)

app.include_router(router)
app.include_router(test_sets_router)
app.include_router(connections_router)
app.include_router(internal_router)
app.mount("/recorder", recorder_app)
app.mount("/telemetry", telemetry_app)

# Mounted last so API path operations win; skipped without a build, so the two-process dev setup still works.
ui_dir = Path(os.getenv("LLM_RELIABILITY_UI_DIR") or Path(__file__).parent / "ui")
if ui_dir.is_dir():
    app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")
