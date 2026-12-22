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

Tests: `backend/tests/unit/test_session_guards.py` and `integration/test_sessions.py`.
