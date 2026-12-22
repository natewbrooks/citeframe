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
