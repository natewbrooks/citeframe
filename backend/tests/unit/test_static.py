"""Built frontend serving: deep links fall back to the index, `/api` never does."""

import pytest
from app.main import create_app
from app.settings import load_settings
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit


@pytest.fixture
def client(tmp_path):
    (tmp_path / "index.html").write_text("<title>Citeframe</title>")
    (tmp_path / "app.js").write_text("console.log(1)")
    return TestClient(create_app(load_settings({"STATIC_PATH": str(tmp_path)})))


def test_serves_files_and_falls_back_to_the_index_for_deep_links(client):
    assert client.get("/app.js").text == "console.log(1)"
    assert "Citeframe" in client.get("/findings").text
    assert "Citeframe" in client.get("/").text


def test_api_paths_are_never_shadowed(client):
    assert client.get("/api/v1/health/live").json() == {"status": "alive"}
    missing = client.get("/api/v1/nope")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
    assert client.get("/%2e%2e/etc/passwd").status_code in (200, 404)
    assert "root:" not in client.get("/..%2f..%2fetc/passwd").text


def test_no_static_path_serves_no_pages(tmp_path):
    client = TestClient(create_app(load_settings({})))
    assert client.get("/").status_code == 404
