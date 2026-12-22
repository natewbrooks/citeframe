"""Use injected migration connections or validated environment configuration."""

from alembic import context
from app.database import create_database_engine
from app.models import Base
from app.settings import load_settings


def run_migrations(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError(
        "Offline migration output is not supported; use a PostgreSQL connection"
    )
elif context.config.attributes.get("connection") is not None:
    run_migrations(context.config.attributes["connection"])
else:
    engine = create_database_engine(load_settings())
    try:
        with engine.connect() as connection:
            run_migrations(connection)
    finally:
        engine.dispose()
