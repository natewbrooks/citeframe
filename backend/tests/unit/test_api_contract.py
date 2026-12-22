"""Committed contract files match the app, and sampled payloads match the schema."""

import json

import pytest
from app import contract
from app.main import app, create_app
from app.schemas import Capabilities, ErrorBody, Quota, SessionBody
from app.settings import load_settings
from fastapi.testclient import TestClient

ORIGIN = "https://app.example"
CONFIGURED = {
    "APP_MODE": "demo",
    "DATABASE_URL": "postgresql://nobody@localhost/none",
    "VISITOR_WORKSPACES_ENABLED": "true",
    "CURRENT_CONSENT_VERSION": "v1",
    "CONSENT_NOTICE": "notice",
    "PRIVACY_CONTACT_EMAIL": "privacy@example.com",
    "SESSION_SECRET": "s",
    "CSRF_SECRET": "c",
    "ALLOWED_ORIGIN": ORIGIN,
    "PUBLIC_CURATED_ENABLED": "true",
    "DEMO_FIXTURES_ENABLED": "true",
}


def test_committed_files_are_current():
    for name, text in contract.build().items():
        assert (contract.DOCS / name).read_text() == text, name


def test_manifest_matches_every_openapi_operation():
    manifest = json.loads(contract.build()["api-routes.json"])
    operations = {
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        for method in item
    }
    assert {(e["method"], e["path"]) for e in manifest} == operations
    assert len(manifest) == len(operations)


def test_changes_need_csrf_and_files_need_a_visitor():
    manifest = json.loads(contract.build()["api-routes.json"])
    for entry in manifest:
        if entry["path"].startswith("/api/v1/personal/"):
            assert entry["access"] == "visitor"
            assert (entry["protection"] == "csrf") == (entry["method"] != "GET")


def test_exported_files_hold_no_private_artifacts():
    for text in contract.build().values():
        assert ".private" not in text and "plan.md" not in text


def test_capabilities_without_credentials_or_fully_configured():
    bare = TestClient(create_app(load_settings({}))).get("/api/v1/capabilities").json()
    full = TestClient(create_app(load_settings(CONFIGURED)))
    full = full.get("/api/v1/capabilities").json()
    for body in (bare, full):
        assert Capabilities.model_validate(body).model_dump() == body
    assert bare["live_ai_enabled"] is False and bare["is_demo"] is False
    assert full["is_demo"] is True and full["current_consent_version"] == "v1"
    assert full["consent_notice"] == "notice" and full["max_documents_per_user"] == 2
    assert "gemini_api_key" not in full
    assert bare["privacy_contact_email"] is None
    assert full["privacy_contact_email"] == CONFIGURED["PRIVACY_CONTACT_EMAIL"]


@pytest.mark.parametrize("path", ["/api/v1/personal/quota", "/api/v1/nowhere"])
def test_error_payloads_match_the_schema(path):
    reply = TestClient(create_app(load_settings(CONFIGURED))).get(path)
    assert reply.status_code in (401, 404)
    ErrorBody.model_validate(reply.json())


def test_schema_models_cover_session_and_quota():
    SessionBody.model_validate(
        {"authenticated": False, "expires_at": None, "csrf_token": None}
    )
    Quota.model_validate(
        {
            "used": 0,
            "limit": None,
            "daily_uploads_remaining": None,
            "daily_ai_jobs_remaining": None,
            "resets_in_seconds": None,
            "live_ai_enabled": False,
        }
    )
