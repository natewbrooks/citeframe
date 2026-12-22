"""Schema readiness: vector extension, migrations at head, one curated workspace."""

from pathlib import Path

import psycopg
from alembic.config import Config
from alembic.script import ScriptDirectory


def schema_is_ready(connection: psycopg.Connection) -> bool:
    head = ScriptDirectory.from_config(
        Config(str(Path(__file__).parents[1] / "alembic.ini"))
    ).get_current_head()
    return connection.execute(
        """SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')
        AND (SELECT array_agg(version_num::text) FROM alembic_version) = ARRAY[%s]
        AND (SELECT count(*) FROM workspaces WHERE kind = 'curated') = 1""",
        (head,),
    ).fetchone() == (True,)
