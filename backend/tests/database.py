"""Guard the disposable integration database target before connecting."""

import sqlalchemy as sa
from app.models import (
    Asset,
    AssetNetwork,
    ChatSession,
    Document,
    Finding,
    PolicyRule,
    SourceFragment,
)
from psycopg.conninfo import conninfo_to_dict

FACT_TABLES = (
    ChatSession,
    Finding,
    AssetNetwork,
    PolicyRule,
    Asset,
    SourceFragment,
    Document,
)


def wipe_curated(engine) -> None:
    with engine.begin() as connection:
        for table in FACT_TABLES:
            connection.execute(sa.delete(table))


def validate_test_database_url(database_url: str) -> str:
    connection = conninfo_to_dict(database_url)
    if (
        connection.get("host") != "test-database"
        or connection.get("dbname") != "citeframe_test"
        or connection.get("user") != "citeframe_test"
        or connection.get("service") is not None
        or connection.get("hostaddr") is not None
    ):
        raise ValueError("Integration tests require the isolated Compose test database")
    return database_url
