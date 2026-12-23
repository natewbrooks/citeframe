#!/bin/sh
# Create the runtime role. The migration owner is the image's POSTGRES_USER.
set -eu
psql -v ON_ERROR_STOP=1 -v password="$RUNTIME_PASSWORD" -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<'SQL'
CREATE ROLE citeframe_runtime LOGIN PASSWORD :'password';
SQL
