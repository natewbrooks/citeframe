#!/bin/sh
# Migrate as the owner, grant the runtime role, then seed the fixtures when asked.
set -eu
alembic -c alembic.ini upgrade head
python -c "
import os, psycopg
with psycopg.connect(os.environ['DATABASE_URL']) as connection:
    connection.execute(open('runtime_role.sql').read())
"
if [ "${SEED_FIXTURES:-false}" = true ]; then python -m app.operator seed; fi
