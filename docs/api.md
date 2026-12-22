# API

Routes live under `/api/v1`. `GET /health/live` needs no database. `GET /health/ready`
returns 503 until the schema is ready. `GET /capabilities` exposes an allowlist of
mode, feature flags and effective limits, never secrets.

Errors use `{"error": {"code", "message", "request_id", "details"?}}`. Every response
carries `X-Request-ID`, which is also logged. Unhandled errors return a generic 500.
Responses are `Cache-Control: no-store` unless a public route sets its own header.

`backend/app/security.py` bounds request bodies at `MAX_REQUEST_BYTES` (413) from
`Content-Length` and while streaming, before any framework spooling. Query strings
and JSON bodies containing U+0000 or unpaired surrogates return 422. Form fields
are checked when multipart routes arrive. Run the server with uvicorn
`--forwarded-allow-ips` set from `TRUSTED_PROXY_HOSTS` to trust proxy headers.

Admin routes depend on `require_admin`: 403 when the admin API is disabled or has no
token (always off in demo), otherwise a `Authorization: Bearer` token is required
(401). No query, cookie or fallback token is accepted.

Tests: `uv run --project backend --frozen pytest backend/tests/unit/test_api_security.py`.
