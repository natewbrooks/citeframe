"""Visitor sessions against real PostgreSQL."""

import datetime
import hashlib
import hmac
import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa
from app.main import create_app
from app.models import AuthSession, Document, User, Workspace
from app.settings import load_settings
from fastapi.testclient import TestClient

ORIGIN = "https://app.example"
BODY = {"consent_version": "v1"}
HEADERS = {"origin": ORIGIN}
HOUR = datetime.timedelta(hours=1)


def build(database_url, **extra):
    settings = load_settings(
        {
            "DATABASE_URL": database_url,
            "VISITOR_WORKSPACES_ENABLED": "true",
            "CURRENT_CONSENT_VERSION": "v1",
            "CONSENT_NOTICE": "notice",
            "SESSION_SECRET": "s",
            "CSRF_SECRET": "c",
            "ALLOWED_ORIGIN": ORIGIN,
            "SESSION_TTL_HOURS": "6",
            "PER_CLIENT_HOURLY_SESSIONS": "none",
            **extra,
        }
    )
    application = create_app(settings)
    return application, TestClient(
        application, base_url="https://testserver", raise_server_exceptions=False
    )


@pytest.fixture
def app_and_client(database_url, migrated_database):
    return build(database_url)


@pytest.fixture
def client(app_and_client):
    return app_and_client[1]


def counts(engine):
    with engine.connect() as connection:
        return tuple(
            connection.execute(
                sa.select(sa.func.count()).select_from(table)
            ).scalar_one()
            for table in (User, Workspace, AuthSession)
        )


def create(client, headers=HEADERS):
    return client.post("/api/v1/session", json=BODY, headers=headers)


def test_create_sets_hardened_cookie_and_stores_only_the_hash(
    client, migrated_database
):
    before = counts(migrated_database)
    reply = create(client)
    assert reply.status_code == 201
    cookie = reply.headers["set-cookie"]
    assert cookie.startswith("__Host-citeframe_session=")
    for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert flag in cookie
    assert "Domain" not in cookie and "Max-Age=21" in cookie
    token = client.cookies.get("__Host-citeframe_session")
    assert len(token) >= 43
    with migrated_database.connect() as connection:
        hashes = connection.execute(sa.select(AuthSession.token_hash)).scalars().all()
    assert hashlib.sha256(token.encode()).hexdigest() in hashes
    assert token not in hashes
    assert counts(migrated_database) == tuple(n + 1 for n in before)
    assert (
        reply.json()["csrf_token"]
        == hmac.new(b"c", token.encode(), "sha256").hexdigest()
    )


def test_get_reports_session_without_creating_and_valid_post_reuses(
    client, migrated_database
):
    before = counts(migrated_database)
    assert client.get("/api/v1/session").json()["authenticated"] is False
    assert counts(migrated_database) == before
    created = create(client).json()
    read = client.get("/api/v1/session")
    assert read.headers["cache-control"] == "no-store"
    assert read.json()["authenticated"] is True
    assert read.json()["csrf_token"] == created["csrf_token"]
    again = create(client)
    assert (
        again.status_code == 200 and again.json()["csrf_token"] == created["csrf_token"]
    )
    assert counts(migrated_database) == tuple(n + 1 for n in before)


def test_forged_expired_url_token_and_cleared_cookie_are_a_new_visitor(
    client, migrated_database
):
    create(client)
    token = client.cookies.get("__Host-citeframe_session")
    client.cookies.clear()
    assert client.get(f"/api/v1/session?token={token}").json()["authenticated"] is False
    client.cookies.set("__Host-citeframe_session", secrets.token_urlsafe(32))
    assert client.get("/api/v1/session").json()["authenticated"] is False
    with migrated_database.begin() as connection:
        connection.execute(
            sa.update(AuthSession)
            .where(AuthSession.token_hash == hashlib.sha256(token.encode()).hexdigest())
            .values(
                created_at=sa.func.now() - 2 * HOUR, expires_at=sa.func.now() - HOUR
            )
        )
    client.cookies.set("__Host-citeframe_session", token)
    assert client.get("/api/v1/session").json()["authenticated"] is False
    assert create(client).status_code == 201


def session_row(engine, token):
    digest = hashlib.sha256(token.encode()).hexdigest()
    with engine.connect() as connection:
        return connection.execute(
            sa.select(AuthSession).where(AuthSession.token_hash == digest)
        ).one()


def test_expiry_slides_but_never_precedes_the_last_file_expiry(
    client, migrated_database
):
    create(client)
    token = client.cookies.get("__Host-citeframe_session")
    row = session_row(migrated_database, token)
    with migrated_database.begin() as connection:
        connection.execute(
            sa.update(AuthSession)
            .where(AuthSession.id == row.id)
            .values(expires_at=sa.func.now() + HOUR)
        )
    now = datetime.datetime.now(datetime.UTC)
    client.get("/api/v1/session")
    slid = session_row(migrated_database, token).expires_at
    assert now + 5 * HOUR < slid < now + 7 * HOUR
    far = now + 48 * HOUR
    with migrated_database.begin() as connection:
        workspace = connection.execute(
            sa.select(Workspace.id).where(Workspace.owner_user_id == row.user_id)
        ).scalar_one()
        connection.execute(
            sa.insert(Document).values(
                workspace_id=workspace,
                workspace_kind="personal",
                filename="a.txt",
                media_type="text/plain",
                document_kind="text",
                sha256="a" * 64,
                size_bytes=1,
                storage_key=f"personal/{workspace}/a",
                object_state="stored",
                status="ready",
                index_status="pending",
                consented_at=sa.func.now(),
                consent_version="v1",
                expires_at=far,
            )
        )
    client.get("/api/v1/session")
    assert session_row(migrated_database, token).expires_at == far


def test_concurrent_first_requests_leave_no_orphans(
    database_url, migrated_database, monkeypatch
):
    application, _ = build(database_url)
    before = counts(migrated_database)

    def first_visit(_):
        visit = TestClient(application, base_url="https://testserver")
        return create(visit).status_code

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(first_visit, range(8))) == [201] * 8
    assert counts(migrated_database) == tuple(n + 8 for n in before)


def test_failed_session_insert_rolls_back_visitor_and_workspace(
    database_url, migrated_database, monkeypatch
):
    application, first = build(database_url)
    monkeypatch.setattr("app.sessions.secrets.token_urlsafe", lambda n: "fixed" * 9)
    assert create(first).status_code == 201
    before = counts(migrated_database)
    second = TestClient(
        application, base_url="https://testserver", raise_server_exceptions=False
    )
    assert create(second).status_code == 500
    assert counts(migrated_database) == before


def test_per_client_limit_ignores_forged_forwarding_headers(
    database_url, migrated_database
):
    for extra, forged in (
        ({}, lambda i: {"x-forwarded-for": f"7.7.7.{i}"}),
        (
            {"TRUSTED_PROXY_HOSTS": "testclient"},
            lambda i: {"x-forwarded-for": f"7.7.7.{i}, 5.5.5.5"},
        ),
    ):
        _, fresh = build(database_url, PER_CLIENT_HOURLY_SESSIONS="2", **extra)
        statuses = []
        for i in range(3):
            fresh.cookies.clear()
            reply = create(fresh, headers={**HEADERS, **forged(i)})
            statuses.append(reply.status_code)
        assert statuses == [201, 201, 429]
        assert int(reply.headers["retry-after"]) > 0


def test_trusted_proxy_separates_real_clients(database_url, migrated_database):
    _, fresh = build(
        database_url, PER_CLIENT_HOURLY_SESSIONS="1", TRUSTED_PROXY_HOSTS="testclient"
    )
    for address, status in (("5.5.5.1", 201), ("5.5.5.2", 201), ("5.5.5.1", 429)):
        fresh.cookies.clear()
        headers = {**HEADERS, "x-forwarded-for": address}
        assert create(fresh, headers=headers).status_code == status


def test_old_consent_version_creates_nothing(client, migrated_database):
    before = counts(migrated_database)
    reply = client.post(
        "/api/v1/session", json={"consent_version": "v0"}, headers=HEADERS
    )
    assert reply.status_code == 409
    assert counts(migrated_database) == before


def test_blocked_and_unknown_regions_are_refused_but_samples_stay_readable(
    database_url, migrated_database, monkeypatch
):
    free_tier = {
        "APP_MODE": "demo",
        "GEMINI_TIER": "free",
        "PRIVACY_CONTACT_EMAIL": "privacy@example.com",
    }
    _, demo = build(database_url, PER_CLIENT_HOURLY_SESSIONS="5", **free_tier)
    before = counts(migrated_database)
    for country in (None, "FR", "GB", "CH"):
        monkeypatch.setattr("app.region.country_of", lambda address, c=country: c)
        reply = create(demo)
        assert reply.status_code == 403
        assert reply.json()["error"]["code"] == "region_unavailable"
    assert demo.get("/api/v1/documents").status_code == 200
    assert counts(migrated_database) == before
    monkeypatch.setattr("app.region.country_of", lambda address: "US")
    assert create(demo).status_code == 201
