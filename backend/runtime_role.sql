-- Run as the migration owner after `alembic upgrade head`. No DDL for the runtime role.
GRANT USAGE ON SCHEMA public TO citeframe_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO citeframe_runtime;
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM citeframe_runtime;
