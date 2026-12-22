"""Policy values and expiry without a database."""

import datetime

from app.policies.deployment_policy import calculate_expiration, effective_limits
from app.settings import load_settings

NOW = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)


def test_demo_and_self_hosted_limits_and_expiry():
    demo = load_settings({"APP_MODE": "demo"})
    assert effective_limits(demo)["max_documents_per_user"] == 2
    assert effective_limits(demo)["daily_ai_jobs_global"] == 100
    assert calculate_expiration(demo, NOW) == NOW + datetime.timedelta(hours=6)
    custom = load_settings({"APP_MODE": "demo", "DOCUMENT_RETENTION_HOURS": "9"})
    assert calculate_expiration(custom, NOW) == NOW + datetime.timedelta(hours=9)
    own = load_settings({})
    assert set(effective_limits(own).values()) >= {None}
    assert effective_limits(own)["max_documents_per_user"] is None
    assert calculate_expiration(own, NOW) is None


def test_capabilities_publish_effective_limits():
    from app.main import create_app
    from fastapi.testclient import TestClient

    body = TestClient(create_app(load_settings({"APP_MODE": "demo"}))).get(
        "/api/v1/capabilities"
    )
    assert body.json()["daily_uploads_per_user"] == 5
    assert body.json()["max_documents_per_user"] == 2
