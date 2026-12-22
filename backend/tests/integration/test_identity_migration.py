"""Constraints must reject invalid identity links independently of HTTP code."""

from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from app.models import Base


def test_curated_seed_and_idempotent_upgrade(migrated_database):
    configuration = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    with migrated_database.begin() as connection:
        configuration.attributes["connection"] = connection
        command.upgrade(configuration, "head")
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM workspaces WHERE kind='curated' AND owner_user_id IS NULL"
            ).scalar_one()
            == 1
        )
        assert (
            compare_metadata(MigrationContext.configure(connection), Base.metadata)
            == []
        )


@pytest.mark.parametrize(
    "kind,owner",
    [
        ("personal", None),
        ("curated", uuid4()),
        ("unknown", None),
        (None, None),
        ("personal", uuid4()),
    ],
)
def test_invalid_workspace_ownership_rejected(database_connection, kind, owner):
    if kind == "curated" and owner is not None:
        database_connection.execute("INSERT INTO users(id) VALUES (%s)", (owner,))
    with pytest.raises(psycopg.IntegrityError):
        with database_connection.transaction():
            database_connection.execute(
                "INSERT INTO workspaces(id,kind,owner_user_id) VALUES (%s,%s,%s)",
                (uuid4(), kind, owner),
            )


def test_singleton_and_personal_ownership_are_unique(database_connection):
    user_id = uuid4()
    database_connection.execute("INSERT INTO users(id) VALUES (%s)", (user_id,))
    database_connection.execute(
        "INSERT INTO workspaces(id,kind,owner_user_id) VALUES (%s,'personal',%s)",
        (uuid4(), user_id),
    )
    for kind, owner in (("curated", None), ("personal", user_id)):
        with pytest.raises(psycopg.errors.UniqueViolation):
            with database_connection.transaction():
                database_connection.execute(
                    "INSERT INTO workspaces(id,kind,owner_user_id) VALUES (%s,%s,%s)",
                    (uuid4(), kind, owner),
                )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with database_connection.transaction():
            database_connection.execute("DELETE FROM users WHERE id=%s", (user_id,))


@pytest.mark.parametrize("global_scope", [True, False])
def test_daily_counter_uniqueness_includes_null_scope(
    database_connection, global_scope
):
    user_id = None if global_scope else uuid4()
    if user_id:
        database_connection.execute("INSERT INTO users(id) VALUES (%s)", (user_id,))
    database_connection.execute(
        "INSERT INTO usage_counters(id,user_id,usage_day) VALUES (%s,%s,DATE '2026-12-22')",
        (uuid4(), user_id),
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        with database_connection.transaction():
            database_connection.execute(
                "INSERT INTO usage_counters(id,user_id,usage_day) VALUES (%s,%s,DATE '2026-12-22')",
                (uuid4(), user_id),
            )
    database_connection.execute(
        "INSERT INTO usage_counters(id,user_id,usage_day) VALUES (%s,%s,DATE '2026-12-23')",
        (uuid4(), user_id),
    )


@pytest.mark.parametrize("column", ["upload_attempts", "ai_jobs"])
def test_negative_counter_rejected(database_connection, column):
    with pytest.raises(psycopg.errors.CheckViolation):
        with database_connection.transaction():
            database_connection.execute(
                psycopg.sql.SQL(
                    "INSERT INTO usage_counters(id,usage_day,{}) VALUES (%s,CURRENT_DATE,-1)"
                ).format(psycopg.sql.Identifier(column)),
                (uuid4(),),
            )


@pytest.mark.parametrize(
    "token_hash,lifetime",
    [
        ("bad", "1 hour"),
        ("A" * 64, "1 hour"),
        ("a" * 64, "0 hours"),
        ("a" * 64, "-1 hour"),
    ],
)
def test_invalid_auth_session_rejected(database_connection, token_hash, lifetime):
    user_id = uuid4()
    database_connection.execute("INSERT INTO users(id) VALUES (%s)", (user_id,))
    with pytest.raises(psycopg.errors.CheckViolation):
        with database_connection.transaction():
            database_connection.execute(
                "INSERT INTO auth_sessions(id,user_id,token_hash,expires_at) VALUES (%s,%s,%s,now() + %s::interval)",
                (uuid4(), user_id, token_hash, lifetime),
            )


def test_user_deletion_cascades_sessions_and_counters(database_connection):
    user_id, session_id, counter_id = uuid4(), uuid4(), uuid4()
    database_connection.execute("INSERT INTO users(id) VALUES (%s)", (user_id,))
    database_connection.execute(
        "INSERT INTO auth_sessions(id,user_id,token_hash,expires_at) VALUES (%s,%s,%s,now()+interval '1 hour')",
        (session_id, user_id, "a" * 64),
    )
    database_connection.execute(
        "INSERT INTO usage_counters(id,user_id,usage_day) VALUES (%s,%s,CURRENT_DATE)",
        (counter_id, user_id),
    )
    database_connection.execute("DELETE FROM users WHERE id=%s", (user_id,))
    assert database_connection.execute(
        "SELECT count(*) FROM auth_sessions WHERE id=%s", (session_id,)
    ).fetchone() == (0,)
    assert database_connection.execute(
        "SELECT count(*) FROM usage_counters WHERE id=%s", (counter_id,)
    ).fetchone() == (0,)


def test_initial_migration_downgrade_and_upgrade(migrated_database):
    configuration = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    with migrated_database.connect() as connection:
        transaction = connection.begin()
        try:
            configuration.attributes["connection"] = connection
            command.downgrade(configuration, "base")
            assert (
                connection.exec_driver_sql("SELECT to_regclass('users')").scalar_one()
                is None
            )
            command.upgrade(configuration, "head")
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM workspaces WHERE kind='curated'"
                ).scalar_one()
                == 1
            )
        finally:
            transaction.rollback()


def test_session_token_uniqueness_and_database_clock(database_connection):
    user_id = uuid4()
    database_connection.execute("INSERT INTO users(id) VALUES (%s)", (user_id,))
    assert database_connection.execute(
        "SELECT created_at=now() FROM users WHERE id=%s", (user_id,)
    ).fetchone() == (True,)
    database_connection.execute(
        "INSERT INTO auth_sessions(id,user_id,token_hash,expires_at) VALUES (%s,%s,%s,now()+interval '1 hour')",
        (uuid4(), user_id, "b" * 64),
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        with database_connection.transaction():
            database_connection.execute(
                "INSERT INTO auth_sessions(id,user_id,token_hash,expires_at) VALUES (%s,%s,%s,now()+interval '1 hour')",
                (uuid4(), user_id, "b" * 64),
            )


def test_migration_cli_uses_environment_configuration(database_url, migrated_database):
    import os
    import subprocess
    import sys

    configuration = Path(__file__).parents[2] / "alembic.ini"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(configuration), "current"],
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert "0002_documents_fragments (head)" in result.stdout
