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

These images are development scaffolds. The release image is described below.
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

## Release image

`Dockerfile` builds the React app on UBI 9 Node and packages it with the backend on UBI 9
Python 3.12 (both pinned by digest, installed from the lockfiles). FastAPI serves the build
from `STATIC_PATH` on the same origin. Unknown paths return `index.html`, except under `/api`,
which keeps its JSON 404. The image runs as a non-root user and carries the app, migrations and
the seven fixture files, but no tests, test fakes, invalid fixtures, private files or secrets. The
frontend build embeds no environment values. UBI base images show packaging for Red Hat, not
experience running Red Hat servers.

`docker-compose.prod.yml` runs the pinned pgvector database, a one-shot `prepare` service and the
app. Put `OWNER_PASSWORD` and `RUNTIME_PASSWORD` (URL-safe) in `.env`, plus any settings from
[config](config.md). The database creates the `citeframe_runtime` login. `prepare` migrates as
the owner, grants the runtime role data access with `backend/runtime_role.sql`, and seeds the
fixtures when `SEED_FIXTURES=true` (needed in demo mode, no Gemini key involved). The app runs
as the runtime role and starts after `prepare` succeeds. Self-hosting needs no provider
credentials. `PORT` (default 8000) sets the listening and published port, bound to loopback.

```
docker compose -f docker-compose.prod.yml up -d --build --wait
python scripts/smoke_release.py --mode self_hosted
```

Data lives in the `database_data` and `originals` volumes, so a restart keeps it. CI
(`release-image.yml`) builds the image, starts both profiles, runs the smoke script, checks
RHEL and non-root, and restarts the stack.
