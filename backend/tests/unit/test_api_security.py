"""Error envelope, request IDs, admin guard, body bound and text checks."""

import json

import pytest
from app.errors import ApiError
from app.main import create_app
from app.security import contains_unsafe_text, require_admin
from app.settings import load_settings
from fastapi import Depends, File, Form, UploadFile
from fastapi.testclient import TestClient

ADMIN = {"ADMIN_API_ENABLED": "true", "ADMIN_TOKEN": "s3cret-token"}


def build(environment=None, **limits):
    application = create_app(load_settings({**(environment or {}), **limits}))

    @application.get("/api/v1/_admin", dependencies=[Depends(require_admin)])
    def admin_route():
        return {"ok": True}

    @application.post("/api/v1/_echo")
    def echo(payload: dict):
        return payload

    @application.get("/api/v1/_domain")
    def domain():
        raise ApiError(409, "conflict", "Wrong state", {"state": "x"})

    @application.get("/api/v1/_boom")
    def boom():
        raise RuntimeError("secret stack detail")

    return TestClient(application, raise_server_exceptions=False)


def test_error_envelope_and_request_id():
    client = build()
    body = client.get("/api/v1/_domain").json()["error"]
    assert body["code"] == "conflict" and body["details"] == {"state": "x"}
    response = client.get("/api/v1/missing")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"


def test_unexpected_error_leaks_nothing():
    response = build().get("/api/v1/_boom")
    assert response.status_code == 500
    assert "secret stack" not in response.text and "Traceback" not in response.text
    assert response.json()["error"]["code"] == "internal_error"


def test_validation_error_uses_envelope():
    response = build().post("/api/v1/_echo", content="not json")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_admin_guard_disabled_without_token():
    client = build()
    assert client.get("/api/v1/_admin").status_code == 403
    assert (
        client.get("/api/v1/_admin", headers={"Authorization": "Bearer x"}).status_code
        == 403
    )
    assert (
        build({"ADMIN_TOKEN": "t"})
        .get("/api/v1/_admin", headers={"Authorization": "Bearer t"})
        .status_code
        == 403
    )


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic s3cret-token"}],
)
def test_admin_guard_rejects_bad_credentials(headers):
    client = build(ADMIN)
    response = client.get("/api/v1/_admin", headers=headers)
    assert response.status_code == 401
    assert "s3cret-token" not in response.text
    assert client.get("/api/v1/_admin?token=s3cret-token").status_code == 401


def test_admin_guard_accepts_header_token():
    response = build(ADMIN).get(
        "/api/v1/_admin", headers={"Authorization": "Bearer s3cret-token"}
    )
    assert response.status_code == 200


def test_declared_oversize_body_rejected():
    client = build({"MAX_REQUEST_BYTES": "1000", "MAX_UPLOAD_BYTES": "500"})
    response = client.post("/api/v1/_echo", content=b"x" * 1001)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_chunked_oversize_body_rejected():
    client = build({"MAX_REQUEST_BYTES": "1000", "MAX_UPLOAD_BYTES": "500"})
    chunks = (b'{"a":"' + b"x" * 400 for _ in range(4))
    response = client.post(
        "/api/v1/_echo", content=chunks, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


@pytest.mark.parametrize("escaped", [r"a\u0000b", r"\ud800"])
def test_unsafe_text_rejected(escaped):
    assert contains_unsafe_text({"k": [json.loads(f'"{escaped}"')]})
    client = build()
    response = client.post(
        "/api/v1/_echo",
        content=f'{{"note":"{escaped}"}}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_text"
    assert client.get("/api/v1/capabilities?q=%00").status_code == 422


def test_safe_text_and_capabilities_allowlist():
    client = build(ADMIN)
    assert client.post("/api/v1/_echo", json={"note": "ok é"}).status_code == 200
    body = client.get("/api/v1/capabilities").json()
    assert body["admin_api_enabled"] is True and body["is_demo"] is False
    assert "s3cret-token" not in str(body)


def test_multipart_text_fields_reject_unsafe_text():
    client = build()

    @client.app.post("/api/v1/_upload")
    async def upload(kind: str = Form(), file: UploadFile = File()):
        return {"kind": kind}

    file = {"file": ("a.txt", b"x")}
    assert (
        client.post("/api/v1/_upload", data={"kind": "text"}, files=file).status_code
        == 200
    )
    response = client.post("/api/v1/_upload", data={"kind": "te\x00xt"}, files=file)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_text"
