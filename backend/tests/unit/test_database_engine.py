"""Database engines reject missing or unsupported connection configuration."""

import pytest
from app.database import create_database_engine
from app.settings import load_settings


def test_engine_requires_postgresql_configuration():
    with pytest.raises(ValueError, match="required"):
        create_database_engine(load_settings({}))
    with pytest.raises(ValueError, match="Only PostgreSQL"):
        create_database_engine(load_settings({"DATABASE_URL": "sqlite:///local.db"}))
    engine = create_database_engine(
        load_settings(
            {"DATABASE_URL": "postgresql://test:test@test-database/citeframe_test"}
        )
    )
    try:
        assert engine.url.drivername == "postgresql+psycopg"
    finally:
        engine.dispose()
