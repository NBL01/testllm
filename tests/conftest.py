import os

import pytest

from llm_reliability_analytics.runner import resend

os.environ["LLM_RELIABILITY_ALLOWED_HOSTS"] = "testserver"  # the host name TestClient sends; read when the app is imported


@pytest.fixture(autouse=True)
def no_ambient_config(monkeypatch, tmp_path):
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG", raising=False)
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "test.duckdb"))  # never the database in data/
    monkeypatch.setattr(resend, "BACKOFF_SECONDS", 0.0)
