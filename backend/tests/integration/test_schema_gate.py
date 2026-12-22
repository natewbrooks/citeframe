"""Schema gate: readiness, migration cycle, foreign key shape and runtime grants."""

from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from app.models import Base
from app.readiness import schema_is_ready

ROOT = Path(__file__).parents[2]


def test_ready_schema(database_connection):
    assert schema_is_ready(database_connection)


@pytest.mark.parametrize(
    "breakage",
    [
        "DELETE FROM workspaces WHERE kind='curated'",
        "UPDATE alembic_version SET version_num='0003_canonical_facts'",
        "DROP EXTENSION vector CASCADE",
    ],
)
def test_broken_schema_is_not_ready(database_connection, breakage):
    database_connection.execute(breakage)
    assert not schema_is_ready(database_connection)


def test_migration_cycle_leaves_no_drift(migrated_database):
    configuration = Config(str(ROOT / "alembic.ini"))
    with migrated_database.connect() as connection:
        transaction = connection.begin()
        try:
            configuration.attributes["connection"] = connection
            command.downgrade(configuration, "base")
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename<>'alembic_version'"
                ).scalar_one()
                == 0
            )
            command.upgrade(configuration, "head")
            assert (
                compare_metadata(MigrationContext.configure(connection), Base.metadata)
                == []
            )
        finally:
            transaction.rollback()


def test_foreign_keys_match_a_unique_target(database_connection):
    rows = database_connection.execute(
        """SELECT c.conname, c.conrelid::regclass::text,
        (SELECT array_agg(format_type(a.atttypid, a.atttypmod) ORDER BY k.n) FROM unnest(c.conkey) WITH ORDINALITY k(attnum, n)
         JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum),
        (SELECT array_agg(format_type(a.atttypid, a.atttypmod) ORDER BY k.n) FROM unnest(c.confkey) WITH ORDINALITY k(attnum, n)
         JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum),
        EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.confrelid AND i.indisunique
                AND i.indpred IS NULL AND i.indnatts = cardinality(c.confkey)
                AND (i.indkey::int2[])[0:i.indnatts - 1] @> c.confkey::int2[]
                AND c.confkey::int2[] @> (i.indkey::int2[])[0:i.indnatts - 1])
        FROM pg_constraint c WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace"""
    ).fetchall()
    assert len(rows) == 16
    for name, _, source_types, target_types, has_unique_target in rows:
        assert source_types == target_types, name
        assert has_unique_target, name


def test_runtime_role_has_dml_without_ddl(database_connection):
    database_connection.execute("CREATE ROLE citeframe_runtime NOLOGIN")
    database_connection.execute((ROOT / "runtime_role.sql").read_text())
    database_connection.execute("SET LOCAL ROLE citeframe_runtime")
    database_connection.execute("INSERT INTO users(id) VALUES (gen_random_uuid())")
    assert schema_is_ready(database_connection)
    for statement in (
        "CREATE TABLE runtime_ddl (id integer)",
        "ALTER TABLE users ADD COLUMN extra integer",
        "DROP TABLE users",
        "UPDATE alembic_version SET version_num='x'",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with database_connection.transaction():
                database_connection.execute(statement)
