"""Liveness remains available without a database; readiness fails safely."""

from app.main import create_app
from app.settings import load_settings
from fastapi.testclient import TestClient


def test_missing_database_keeps_process_live():
    with TestClient(create_app(load_settings({}))) as client:
        assert client.get("/api/v1/health/live").json() == {"status": "alive"}
        response = client.get("/api/v1/health/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}


def test_unreachable_database_is_not_ready():
    settings = load_settings(
        {"DATABASE_URL": "postgresql://unused:secret@127.0.0.1:1/missing"}
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/health/ready")
        assert response.status_code == 503
        assert "secret" not in response.text
        assert client.get("/api/v1/health/live").status_code == 200
