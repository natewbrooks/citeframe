# Visitor sessions

There are no accounts. A visitor is an anonymous cookie session that owns one personal
workspace. Code: `backend/app/sessions.py`, `region.py`, `ratelimit.py`.

- `POST /session` needs the exact `ALLOWED_ORIGIN`, the current consent version (409 if
  outdated), an allowed region (403) and the per-client hourly limit (429 with
  `Retry-After`). One transaction creates the visitor, workspace and session (201).
  A valid cookie returns 200 and creates nothing. 404 when visitor workspaces are
  unavailable (disabled, or missing consent text, secrets or origin).
- `GET /session` reports `authenticated`, `expires_at` and the CSRF token, creates
  nothing and is `no-store`. An unknown, expired or forged cookie is a new visitor.
- The token is 256 random bits, sent only in a `__Host-citeframe_session` cookie
  (`Secure`, `HttpOnly`, `SameSite=Lax`, host-only, `Path=/`) and stored as SHA-256.
  Every authenticated request slides the expiry to now plus `SESSION_TTL_HOURS`, never
  earlier than the visitor's last document expiry.
- The CSRF token is `HMAC-SHA256(CSRF_SECRET, session token)`. Changes need the
  `X-CSRF-Token` header and the exact `Origin` (`require_csrf`).
- Client addresses feed in-memory limits only (one replica) and are never stored. The
  address is the peer, or the last untrusted `X-Forwarded-For` hop when the peer is in
  `TRUSTED_PROXY_HOSTS`. Otherwise forwarding headers are ignored.
- Region block: with `AI_BLOCKED_REGIONS` set and `GEMINI_TIER` not `paid`, session
  creation is refused for EEA, UK, CH and unknown countries. The lookup uses the bundled
  `backend/app/data/ip-country.mmdb` (CC0, [ip-location-db](https://github.com/sapics/ip-location-db)
  `geo-whois-asn-country` 2.3.2026061719, sha256 `c5f7c0e9...652`) through `maxminddb`.
  No lookup service is called. Samples stay readable. A VPN can bypass the block, and
  registry data can misplace some addresses. Refresh by replacing the file.

## Workspace isolation

`backend/app/personal.py` mounts only read routes: `GET /personal/documents/{id}`,
`/fragments`, `/download` and `GET /personal/evidence/{fragment_id}`. The workspace
comes from the cookie session (`Visitor.workspace_id`) and every query filters on it, so
a foreign, unknown or forged ID is a 404 and no client-supplied workspace is read.
Anonymous requests get 401. Expired or deleting files show only `{id, status,
can_delete}` and their fragments, download and evidence return 404. Responses are
`no-store`. `generation.resolve_documents` is the one function that turns submitted file
IDs into an allowed list (ready samples plus the visitor's eligible files, empty means
all, anything else 404), and retrieval and answers take workspace IDs from it. Upload,
chat routes are not mounted yet.

Personal writes need the session cookie, exact Origin and CSRF token. `POST
/personal/documents` (multipart `file`, `consent_version`) refuses an outdated consent
version (409), takes the kind from the extension (`.pdf`, `.docx`, `.xlsx`, `.txt`, else
422) and admits through the deployment policy: daily upload charge, duplicate (200), then
the document cap (409). The row stores the consent version and the configured expiry (NULL
when retention is off), then parses to general fragments only, no curated facts.
`POST /personal/documents/{id}/retry` re-verifies and re-parses. `POST
/personal/documents/{id}/index` charges one daily AI attempt before the provider call and
needs live AI. `GET /personal/documents` lists the owner's files.

`DELETE /personal/documents/{id}` (204, repeatable) works on any owned file, expired ones
included. One transaction marks it `deleting`, sets `index_status=pending` and a null
profile, drops its vectors and deletes every chat that submitted its ID in
`query_context.file_ids` or cited one of its fragments, so other chats survive. Then the
object is deleted (already absent counts) and only afterward the row and fragments, which
frees the document cap. A storage failure returns 503 and keeps the `deleting` row for a
retry. Another visitor's ID is a 404.

Tests: `backend/tests/unit/test_session_guards.py`, `integration/test_sessions.py` and
`integration/test_personal_isolation.py`.

## Deployment policy

`backend/app/policies/deployment_policy.py` is the only place limits are applied, at
admission before any storage PUT or model call. Parsers, storage and retrieval do not
know the mode. Callers take `reserve_operation_permit` (a permit when
`MAX_CONCURRENT_OPERATIONS` is set, then the workspace lock) and pass its transaction.

- `admit_upload` charges the upload attempt, returns an existing duplicate's ID, or
  enforces `MAX_DOCUMENTS_PER_USER` by counting every retained row (reserved, failed,
  deleting and expired included). A full workspace is a 409 before any reservation.
- `reserve_usage` counts one `upload` or `ai` attempt per UTC day against the global then
  the visitor cap, with row locks in that order. A refused attempt is not charged, and
  nothing is refunded. A disabled cap writes no counter row. The 429 carries
  `Retry-After` until midnight UTC.
- `calculate_expiration` returns the new file's deadline, or None without retention.
- `GET /capabilities` publishes `effective_limits`. `GET /personal/quota` returns
  `used`, `limit`, remaining daily attempts and seconds to reset (null when disabled).

The schema has no count or size constraint, so the same migrations serve both modes.
The personal upload and index routes call these functions, and chat will in DI-S06.
Tests: `integration/test_deployment_policy.py`, `integration/test_personal_upload.py`.

## Cleanup

`backend/app/cleanup.py` runs once at startup and every `CLEANUP_INTERVAL_MINUTES` while
visitor workspaces are available. A pass deletes expired personal files and retries
half-finished deletes (up to 100 per pass, expiry compared with database time, files
without a stored expiry and curated files never), recovers stale `reserved`, `processing`
and `indexing` rows, drops expired sessions, visitors with no live session, file or chat,
and usage counters older than two days. Each file takes the normal per-workspace lock, so a
busy workspace is skipped until the next pass. `GET /session` runs the same file purge for
the returning visitor's workspace so an expired file does not wait for the schedule. Reads
already hide expired files, so cleanup is never the access control. Logs hold counts and
IDs only. There is no orphan scan. Tests: `integration/test_personal_upload.py`.
