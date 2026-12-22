"""Only the Compose test service may supply an integration database."""

import os
from pathlib import Path

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from app.database import create_database_engine
from app.models import (
    Asset,
    AssetNetwork,
    Document,
    Finding,
    PolicyRule,
    SourceFragment,
)
from app.settings import load_settings
from tests.database import validate_test_database_url


@pytest.fixture(scope="session")
def database_url():
    return validate_test_database_url(os.environ.get("TEST_DATABASE_URL", ""))


@pytest.fixture(scope="session")
def migrated_database(database_url):
    engine = create_database_engine(load_settings({"DATABASE_URL": database_url}))
    configuration = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
        configuration.attributes["connection"] = connection
        command.upgrade(configuration, "head")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def database_connection(database_url, migrated_database):
    with psycopg.connect(database_url) as connection:
        try:
            yield connection
        finally:
            connection.rollback()


FACT_TABLES = (Finding, AssetNetwork, PolicyRule, Asset, SourceFragment, Document)


@pytest.fixture
def clean_curated(migrated_database):
    def wipe():
        with migrated_database.begin() as connection:
            for table in FACT_TABLES:
                connection.execute(sa.delete(table))

    wipe()
    yield
    wipe()
