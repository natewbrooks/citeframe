# Local development

Install Docker Engine with Compose, Python 3.12 with uv, and Node 24 with npm.
Run `make dev`, then open http://localhost:5173. Vite proxies /api to FastAPI,
so browser requests use one origin without frontend API credentials.
`make stop` stops this project's containers; persistent dev volumes remain.
Do not use `down -v` unless intentionally discarding development data.
Run `python scripts/smoke_local_stack.py` to check UI, proxy and health routes.

`make test-db` starts an isolated, ephemeral citeframe_test database.
No database service publishes a host port. Use Compose exec/run to reach it.
Local passwords are disposable development values, never deployment secrets.
The dev app ports bind to loopback; no cloud resources are created.

The images are development scaffolds, not the final production UBI build.
Readiness currently checks database connectivity only. Schema, extension and
fixture verification will be added alongside migrations and seeding.
The pinned database image runs PostgreSQL 16.16 with pgvector 1.0.0 available;
migrations will create the extension.
No model key is needed. No migrations or application tables exist yet.

References: [FastAPI containers](https://fastapi.tiangolo.com/deployment/docker/),
[Vite proxy](https://vite.dev/config/server-options.html#server-proxy),
[pgvector](https://github.com/pgvector/pgvector).

Run `make migrate` after the backend image is rebuilt to apply current Alembic
migrations. This uses local development credentials; production migration and
runtime roles are not provisioned yet.
