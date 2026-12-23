# API

Routes live under `/api/v1`. `GET /health/live` needs no database. `GET /health/ready`
returns 503 until the schema is ready (and, when `DEMO_FIXTURES_ENABLED`, until the
seeded fixtures verify, see the [runbook](runbook.md)). `GET /capabilities` exposes an allowlist of
mode, feature flags and effective limits, never secrets.

Errors use `{"error": {"code", "message", "request_id", "details"?}}`. Every response
carries `X-Request-ID`, which is also logged. Unhandled errors return a generic 500.
Responses are `Cache-Control: no-store` unless a public route sets its own header.

`backend/app/security.py` bounds request bodies at `MAX_REQUEST_BYTES` (413) from
`Content-Length` and while streaming, before any framework spooling. Query strings
and JSON bodies containing U+0000 or unpaired surrogates return 422. Form fields
are checked in multipart bodies too. `X-Forwarded-For` is read only when the
connecting peer is listed in `TRUSTED_PROXY_HOSTS` (see [auth](auth.md)).

Document routes (`backend/app/documents.py`): `GET /documents`, `/documents/{id}` and
`/documents/{id}/fragments` return ready curated records to anyone when
`PUBLIC_CURATED_ENABLED` is true (id, name, kind, size, status only), and everything
including failed rows and error codes to a valid admin bearer token. Without either they
return 401 or 403. Lists take `limit` (default and cap from settings), `offset`, and
`status` and `kind` filters, and return `{items, total}`. `POST /documents` (multipart
`kind`, `file`), `/documents/{id}/retry` and `GET /documents/{id}/download` are admin
only. Upload returns 201 once parsed, 200 for a byte-identical duplicate, 409 for a kind
mismatch or canonical conflict and 422 with the stored document ID for an invalid file.
Download and retry re-verify size and hash: a confirmed missing or altered original
marks the row failed (409), a storage error returns 503 and changes nothing.

Admin routes depend on `require_admin`: 403 when the admin API is disabled or has no
token (always off in demo), otherwise a `Authorization: Bearer` token is required
(401). No query, cookie or fallback token is accepted.

Tests: `uv run --project backend --frozen pytest backend/tests/unit/test_api_security.py`.

Deadlines (`backend/app/deadlines.py`): `due_on = discovered_on + policy days`. For open
findings `days_overdue = max(0, as_of - due_on)` and due today is not overdue. A missing
policy is unknown: open findings return null `due_on`, `days_overdue` and `overdue`.
Resolved findings keep a known `due_on` with null `days_overdue` and `overdue` false.
`compute_deadline` and the SQL `deadline_columns` (used with a LEFT JOIN to the policy
rule) share these rules and are tested against each other on PostgreSQL.

Curated reads (`backend/app/queries.py`) follow the same access rule as documents:
`GET /assets` (`environment`, `hostname`), `GET /findings` (`severity`, `environment`,
`asset`, `status` open by default or `resolved` or `all`, `overdue`, `as_of`),
`GET /overview` (`as_of`) and `GET /evidence/{fragment_id}`. Bad filters return 422.
Lists return `{items, total}` ordered by severity, discovery date and ID (assets by
hostname). Findings and overview share one query and the deadline SQL, include only
findings with `discovered_on <= as_of`, and return the effective `as_of`. `overdue=false`
means known not overdue. Missing network or policy is null. Each row has `sources`
fragment IDs that resolve through `/evidence`. The default `as_of` is the fixture
manifest date when `DEMO_FIXTURES_ENABLED`, else the UTC date, also in `/capabilities`.

`POST /personal/documents` is also limited per client by `PER_CLIENT_HOURLY_UPLOADS` (429 with
`Retry-After`), checked after consent and file type.

`GET /demo/examples` (`backend/app/demo.py`, same access as curated reads) returns the recorded
examples in `DEMO_EXAMPLES`. Each carries its question, filters, `as_of`, the pinned fixture path
and hash, facts computed from the current snapshot with source IDs and locators, and a
`recorded_example` text labeled as not live. An example is dropped when the fixture hash or the
computed finding codes differ from the pinned values. With demo fixtures disabled or unverified the
list is empty (200). No model is called.

Chat routes (`backend/app/chat.py`, visitor cookie, under `/personal/chat`): `POST` and `GET
/sessions`, `DELETE /sessions/{id}`, `GET /sessions/{id}/messages?after=&limit=` and `POST
/sessions/{id}/messages` (`message`, `consent_version`, `expected_last_sequence`, optional
`file_ids` and `intent`). Changes need Origin and CSRF. A send checks, in order: body size (422),
consent (409), live AI (503), the per-client hourly limit `PER_CLIENT_HOURLY_AI_JOBS` (429), the
file IDs (404 for any foreign, expired, deleting or unready file, empty means every eligible
file), the permit and workspace lock (409 `operation_busy`), the sequence (409) and the daily AI
budget (429), and only then calls the provider. A provider failure stores no turn and the
charge is not refunded. Message text is never logged.

## Contract and typed client

`make api-contract` exports `docs/openapi.json` and `docs/api-routes.json` (method, path,
access, and CSRF or Origin protection for every route) from `backend/app/contract.py`, then
generates `frontend/src/api/schema.d.ts` with `openapi-typescript`. `make api-check` fails when
any of the three is stale, and runs in `make check` and CI. Response models in
`backend/app/schemas.py` cover capabilities, session, quota, personal document lists, chat
sessions and messages, demo examples and the error body, and every router documents the error body as the default response. Other routes
stay untyped JSON until their screens need them. Add a response model with the route that
needs it, then regenerate.
