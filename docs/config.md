# Configuration

`backend/app/constants.py` owns immutable defaults and demo overrides.
`backend/app/settings.py:load_settings` resolves defaults, the server-owned
`APP_MODE` profile, then explicitly present environment variables. Names are
uppercase field names; units appear in each setting name. Missing values retain
profile defaults. The case-insensitive literal `none` disables optional caps;
an empty string is not a disabled cap. Invalid settings prevent startup.

Self-hosted is the default: no document-count cap or retention deadline,
visitor workspaces and public curated reads off. `APP_MODE=demo` enables the
portfolio profile. Operators can change positive demo limits, but cannot remove
required count, retention, budget or concurrency bounds or enable admin writes.
Both profiles use the same schema; vector dimensions are a migration contract.

Configure credentials only in the server environment. Admin access requires an
explicit enabled flag and token. AI requires a key and both configured model
names. Demo visitor admission additionally requires free-tier disclosure,
contact, consent, origin and session configuration. These properties describe
configuration readiness; routes and provider adapters are implemented separately.
Never serialize settings into a public response; expose an explicit allowlist.

Request, parser, storage, context and retry bounds are finite in both profiles.
The configured provider token ceiling is conservative; actual model compatibility
must be verified when wiring the provider. Frontend limits will come from API
capabilities, not copied defaults. Existing stored expiries remain unchanged.

`FIXTURES_PATH` locates the packaged fixtures (manifest, expected counts and bytes) used
by the operator commands and the demo readiness gate. See the [runbook](runbook.md).

Run `uv run --project backend --frozen pytest backend/tests/unit/test_settings.py`.
