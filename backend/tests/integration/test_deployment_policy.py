"""Admission limits on PostgreSQL: count cap, daily counters and permits."""

import datetime
import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
import sqlalchemy as sa
from app.errors import ApiError
from app.main import create_app
from app.models import Document, UsageCounter, User, Workspace
from app.policies.deployment_policy import (
    admit_upload,
    reserve_operation_permit,
    reserve_usage,
)
from app.settings import load_settings
from app.workflow import OperationBusy
from fastapi.testclient import TestClient

DAY = datetime.date(2026, 12, 22)


@pytest.fixture(autouse=True)
def _clean(clean_curated, migrated_database):
    with migrated_database.begin() as connection:
        connection.execute(sa.delete(UsageCounter))


def settings_for(database_url, **extra):
    return load_settings({"DATABASE_URL": database_url, **extra})


def visitor(engine):
    with engine.begin() as connection:
        user = connection.execute(sa.insert(User).returning(User.id)).scalar_one()
        workspace = connection.execute(
            sa.insert(Workspace)
            .values(owner_user_id=user, kind="personal")
            .returning(Workspace.id)
        ).scalar_one()
    return user, workspace


def insert_row(connection, workspace, sha256, **overrides):
    values = (
        dict(
            workspace_id=workspace,
            workspace_kind="personal",
            filename="a.txt",
            media_type="text/plain",
            document_kind="text",
            sha256=sha256,
            size_bytes=1,
            storage_key=f"personal/{workspace}/{uuid4()}",
            object_state="uncertain",
            status="reserved",
            index_status="pending",
            consented_at=sa.func.now(),
            consent_version="v1",
        )
        | overrides
    )
    return connection.execute(
        sa.insert(Document).values(**values).returning(Document.id)
    ).scalar_one()


class CountingStore:
    def __init__(self):
        self.puts = []

    def put(self, key, data):
        self.puts.append(key)


def upload(engine, settings, store, user, workspace, content: bytes):
    """What the personal upload service does: admit, reserve, then PUT."""
    sha = hashlib.sha256(content).hexdigest()
    while True:
        try:
            with reserve_operation_permit(engine, settings, workspace) as operation:
                with operation.transaction() as connection:
                    existing = admit_upload(connection, settings, user, workspace, sha)
                    if existing:
                        return "duplicate"
                    insert_row(connection, workspace, sha)
                store.put(sha, content)
                return "created"
        except OperationBusy:
            time.sleep(0.01)


def rows(engine, workspace):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(sa.func.count()).where(Document.workspace_id == workspace)
        ).scalar_one()


@pytest.mark.parametrize(
    "extra,accepted",
    [
        ({"APP_MODE": "demo"}, 2),
        ({"APP_MODE": "demo", "MAX_DOCUMENTS_PER_USER": "3"}, 3),
        ({}, 5),
    ],
)
def test_count_cap_is_enforced_without_put_on_denial(
    database_url, migrated_database, extra, accepted
):
    settings = settings_for(database_url, **extra)
    user, workspace = visitor(migrated_database)
    store = CountingStore()
    results = []
    for index in range(5):
        try:
            results.append(
                upload(
                    migrated_database, settings, store, user, workspace, b"%d" % index
                )
            )
        except ApiError as error:
            assert error.status_code == 409 and error.code == "document_limit"
            results.append("full")
    assert results == ["created"] * accepted + ["full"] * (5 - accepted)
    assert len(store.puts) == accepted == rows(migrated_database, workspace)


def test_failed_deleting_and_expired_rows_count_toward_the_cap(
    database_url, migrated_database
):
    settings = settings_for(database_url, MAX_DOCUMENTS_PER_USER="4")
    user, workspace = visitor(migrated_database)
    states = [
        dict(status="failed", object_state="uncertain", error_code="x"),
        dict(status="deleting", object_state="stored"),
        dict(
            status="ready",
            object_state="stored",
            created_at=sa.func.now() - sa.text("interval '2 hours'"),
            expires_at=sa.func.now() - sa.text("interval '1 hour'"),
        ),
        dict(),
    ]
    with migrated_database.begin() as connection:
        for index, extra in enumerate(states):
            insert_row(connection, workspace, f"{index}" * 64, **extra)
    store = CountingStore()
    with pytest.raises(ApiError) as error:
        upload(migrated_database, settings, store, user, workspace, b"new")
    assert error.value.code == "document_limit" and store.puts == []


def test_duplicate_adds_no_row_even_when_full(database_url, migrated_database):
    settings = settings_for(database_url, MAX_DOCUMENTS_PER_USER="1")
    user, workspace = visitor(migrated_database)
    store = CountingStore()
    assert (
        upload(migrated_database, settings, store, user, workspace, b"same")
        == "created"
    )
    assert (
        upload(migrated_database, settings, store, user, workspace, b"same")
        == "duplicate"
    )
    assert rows(migrated_database, workspace) == 1 and len(store.puts) == 1


def test_concurrent_uploads_never_exceed_the_cap(database_url, migrated_database):
    settings = settings_for(
        database_url, MAX_DOCUMENTS_PER_USER="2", MAX_CONCURRENT_OPERATIONS="8"
    )
    user, workspace = visitor(migrated_database)
    store = CountingStore()

    def attempt(index):
        try:
            return upload(
                migrated_database, settings, store, user, workspace, b"%d" % index
            )
        except ApiError:
            return "full"

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(attempt, range(8)))
    assert results.count("created") == 2 and results.count("full") == 6
    assert len(store.puts) == rows(migrated_database, workspace) == 2


def counter(engine, owner, day=DAY):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(UsageCounter.upload_attempts, UsageCounter.ai_jobs).where(
                UsageCounter.user_id.is_not_distinct_from(owner),
                UsageCounter.usage_day == day,
            )
        ).one_or_none()


def reserve(engine, settings, user, kind="upload", day=DAY):
    with engine.begin() as connection:
        reserve_usage(connection, settings, user, kind, day)


def test_user_cap_is_not_charged_when_refused_and_never_refunded(
    database_url, migrated_database
):
    settings = settings_for(database_url, DAILY_UPLOADS_PER_USER="2")
    user, workspace = visitor(migrated_database)
    reserve(migrated_database, settings, user)
    reserve(migrated_database, settings, user)
    with pytest.raises(ApiError) as error:
        reserve(migrated_database, settings, user)
    assert error.value.status_code == 429
    assert int(error.value.headers["Retry-After"]) > 0
    assert counter(migrated_database, user) == (2, 0)
    with migrated_database.begin() as connection:
        sha = "d" * 64
        insert_row(connection, workspace, sha)
        connection.execute(sa.delete(Document).where(Document.sha256 == sha))
    assert counter(migrated_database, user) == (2, 0)
    assert counter(migrated_database, None) is None


def test_global_cap_spans_visitors_and_resets_at_utc_midnight(
    database_url, migrated_database
):
    settings = settings_for(database_url, DAILY_AI_JOBS_GLOBAL="3")
    users = [visitor(migrated_database)[0] for _ in range(4)]
    for user in users[:3]:
        reserve(migrated_database, settings, user, "ai")
    with pytest.raises(ApiError) as error:
        reserve(migrated_database, settings, users[3], "ai")
    assert error.value.details == {"scope": "global"}
    assert counter(migrated_database, None) == (0, 3)
    assert counter(migrated_database, users[3]) is None
    reserve(
        migrated_database, settings, users[3], "ai", DAY + datetime.timedelta(days=1)
    )
    assert counter(migrated_database, None, DAY + datetime.timedelta(days=1)) == (0, 1)
    assert counter(migrated_database, None) == (0, 3)


def test_counter_race_creates_one_row_and_never_overshoots(
    database_url, migrated_database
):
    settings = settings_for(
        database_url, DAILY_UPLOADS_PER_USER="5", DAILY_UPLOADS_GLOBAL="7"
    )
    users = [visitor(migrated_database)[0] for _ in range(2)]
    barrier = threading.Barrier(12)

    def attempt(index):
        barrier.wait()
        try:
            reserve(migrated_database, settings, users[index % 2])
            return True
        except ApiError:
            return False

    with ThreadPoolExecutor(12) as pool:
        admitted = list(pool.map(attempt, range(12)))
    assert admitted.count(True) == 7
    assert counter(migrated_database, None) == (7, 0)
    with migrated_database.connect() as connection:
        globals_ = connection.execute(
            sa.select(sa.func.count()).where(
                UsageCounter.user_id.is_(None), UsageCounter.usage_day == DAY
            )
        ).scalar_one()
    assert globals_ == 1
    assert all(counter(migrated_database, u)[0] <= 5 for u in users)


def test_disabled_caps_write_no_counters(database_url, migrated_database):
    settings = settings_for(database_url)
    user, _ = visitor(migrated_database)
    for kind in ("upload", "ai"):
        reserve(migrated_database, settings, user, kind)
    with migrated_database.connect() as connection:
        assert (
            connection.execute(
                sa.select(sa.func.count()).select_from(UsageCounter)
            ).scalar_one()
            == 0
        )


def test_ai_provider_is_not_called_when_the_budget_is_spent(
    database_url, migrated_database
):
    settings = settings_for(database_url, DAILY_AI_JOBS_PER_USER="1")
    user, _ = visitor(migrated_database)
    calls = []

    def index_job():
        reserve(migrated_database, settings, user, "ai")
        calls.append("embed")

    index_job()
    with pytest.raises(ApiError):
        index_job()
    assert calls == ["embed"]


def test_demo_permits_limit_concurrent_operations(database_url, migrated_database):
    settings = settings_for(database_url, APP_MODE="demo")
    spaces = [visitor(migrated_database)[1] for _ in range(4)]
    from contextlib import ExitStack

    with ExitStack() as stack:
        for workspace in spaces[:3]:
            stack.enter_context(
                reserve_operation_permit(migrated_database, settings, workspace)
            )
        with pytest.raises(OperationBusy):
            with reserve_operation_permit(migrated_database, settings, spaces[3]):
                pass
    with reserve_operation_permit(migrated_database, settings, spaces[3]):
        pass


def test_quota_route_reports_usage_and_disabled_caps(database_url, migrated_database):
    def quota(**extra):
        settings = settings_for(
            database_url,
            VISITOR_WORKSPACES_ENABLED="true",
            CURRENT_CONSENT_VERSION="v1",
            CONSENT_NOTICE="n",
            SESSION_SECRET="s",
            CSRF_SECRET="c",
            ALLOWED_ORIGIN="https://app.example",
            PER_CLIENT_HOURLY_SESSIONS="none",
            **extra,
        )
        client = TestClient(create_app(settings), base_url="https://testserver")
        client.post(
            "/api/v1/session",
            json={"consent_version": "v1"},
            headers={"origin": "https://app.example"},
        )
        return client

    own = quota().get("/api/v1/personal/quota")
    assert own.json() == {
        "used": 0,
        "limit": None,
        "daily_uploads_remaining": None,
        "daily_ai_jobs_remaining": None,
        "resets_in_seconds": None,
        "live_ai_enabled": False,
    }
    assert own.headers["cache-control"] == "no-store"
    capped = (
        quota(DAILY_UPLOADS_PER_USER="5", MAX_DOCUMENTS_PER_USER="2")
        .get("/api/v1/personal/quota")
        .json()
    )
    assert capped["limit"] == 2 and capped["daily_uploads_remaining"] == 5
    assert capped["daily_ai_jobs_remaining"] is None and capped["resets_in_seconds"] > 0
