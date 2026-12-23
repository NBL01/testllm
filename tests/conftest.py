import os

import pytest

os.environ["LLM_RELIABILITY_ALLOWED_HOSTS"] = "testserver"  # the host name TestClient sends; read when the app is imported


@pytest.fixture(autouse=True)
def no_ambient_config(monkeypatch):
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG", raising=False)
