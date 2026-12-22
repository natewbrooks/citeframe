"""Real PostgreSQL connectivity before schema migrations land."""

import psycopg
from app.main import create_app
from app.settings import load_settings
from fastapi.testclient import TestClient


def test_postgresql_version_and_vector_availability(database_connection):
    version = database_connection.execute("SHOW server_version_num").fetchone()[0]
    assert 160000 <= int(version) < 170000
    available = database_connection.execute(
        "SELECT default_version FROM pg_available_extensions WHERE name = 'vector'"
    ).fetchone()
    assert available == ("1.0.0",)


def test_readiness_uses_real_test_database(database_url):
    client = TestClient(create_app(load_settings({"DATABASE_URL": database_url})))
    assert client.get("/api/v1/health/ready").json() == {"status": "ready"}


def test_transactions_roll_back_between_connections(database_url, database_connection):
    database_connection.execute("CREATE TABLE harness_rollback (id integer)")
    database_connection.rollback()
    with psycopg.connect(database_url) as other_connection:
        assert other_connection.execute(
            "SELECT to_regclass('harness_rollback')"
        ).fetchone() == (None,)
