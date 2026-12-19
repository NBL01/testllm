import pytest


@pytest.fixture(autouse=True)
def no_ambient_config(monkeypatch):
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG", raising=False)
