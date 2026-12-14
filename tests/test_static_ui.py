import importlib

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics import main


@pytest.fixture
def reload_main(monkeypatch):
    yield lambda: importlib.reload(main).app
    monkeypatch.undo()
    importlib.reload(main)


def test_bundled_ui_is_served_and_path_operations_win(tmp_path, monkeypatch, reload_main) -> None:
    for name in ("index.html", "jobs/index.html", "jobs/detail/index.html", "404.html"):
        page = tmp_path / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"<html>{name}</html>")
    monkeypatch.setenv("LLM_RELIABILITY_UI_DIR", str(tmp_path))
    client = TestClient(reload_main())

    jobs = client.get("/jobs/")
    assert jobs.status_code == 200 and "text/html" in jobs.headers["content-type"]
    assert "jobs/index.html" in jobs.text
    detail = client.get("/jobs/detail/?id=x")
    assert detail.status_code == 200 and "jobs/detail/index.html" in detail.text
    assert client.get("/health").json() == {"status": "ok"}
    missing = client.get("/_next/missing.js")
    assert missing.status_code == 404 and missing.text == "<html>404.html</html>"


def test_app_serves_the_api_without_a_ui_build(tmp_path, monkeypatch, reload_main) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_UI_DIR", str(tmp_path / "absent"))
    client = TestClient(reload_main())

    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/jobs/").status_code == 404
