"""Admin writes stay off in the demo and without a token, before any database use."""

import pytest
from app.main import create_app
from app.settings import load_settings
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "environment,expected",
    [({"APP_MODE": "demo"}, 403), ({}, 403)],
)
def test_admin_routes_are_closed(environment, expected):
    client = TestClient(create_app(load_settings(environment)))
    upload = client.post(
        "/api/v1/documents", data={"kind": "text"}, files={"file": ("a.txt", b"x")}
    )
    assert upload.status_code == expected
    assert upload.json()["error"]["code"] == "admin_disabled"
    for path in ("download", "retry"):
        method = client.post if path == "retry" else client.get
        id_ = "00000000-0000-0000-0000-000000000000"
        assert method(f"/api/v1/documents/{id_}/{path}").status_code == 403


@pytest.mark.parametrize(
    "path",
    [
        "assets",
        "findings",
        "overview",
        "evidence/" + "0" * 8 + "-0000-0000-0000-" + "0" * 12,
    ],
)
def test_curated_reads_need_admin_unless_public(path):
    client = TestClient(create_app(load_settings({})))
    assert client.get(f"/api/v1/{path}").status_code == 403
