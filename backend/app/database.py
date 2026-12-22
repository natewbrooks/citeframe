"""Construct PostgreSQL connections without logging credentials."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from app.settings import Settings


def create_database_engine(settings: Settings) -> Engine:
    if settings.database_url is None:
        raise ValueError("Database URL is required for database operations")
    url = make_url(settings.database_url.get_secret_value())
    if url.drivername not in ("postgresql", "postgresql+psycopg"):
        raise ValueError("Only PostgreSQL with psycopg is supported")
    return create_engine(
        url.set(drivername="postgresql+psycopg"),
        poolclass=NullPool,
        connect_args={"connect_timeout": settings.database_connect_timeout_seconds},
    )
