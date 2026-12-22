# Operator runbook

Run from the backend environment (`python -m app.operator ...`) with the same settings
as the app. Each command exits nonzero and lists problems on stderr when anything fails.

- `seed`: ingest the packaged fixtures (`FIXTURES_PATH`, default `fixtures/`) in
  dependency order, then verify. Idempotent, no network or AI calls, and it retries
  failed rows and fails stale ones first. Run it before public serving.
- `verify`: compare the curated workspace to `manifest.json` and `expected.json`. Each
  kinded file must exist once with the manifest hash and kind, be `ready` and `stored`,
  have an original whose bytes match the hash and fragment locators equal to a fresh
  parse. No extra curated documents may exist, and asset, network, finding and policy
  counts must match.
- `index`: embed the sample PDF with the configured Gemini model (needs `GEMINI_API_KEY`
  and `EMBEDDING_MODEL`). Fails stale `indexing` rows first and skips a PDF already
  indexed with the current profile.
- `reset --confirm`: delete all curated data, then reseed and verify. It first deletes
  every visitor chat that cites a sample (the FK would block the reset), then facts,
  fragments and documents in FK order under the curated workspace lock, then the
  originals. If it fails midway readiness stays down. Rerun `seed` (or `reset`) to repair.
  Objects left by a failed delete wait for the orphan scan (not built yet).

Readiness: `GET /api/v1/health/ready` also runs the database part of `verify` when
`DEMO_FIXTURES_ENABLED` is true (always in demo mode), so a missing seed, wrong hash,
extra document or failed fixture returns 503. A lost original is only noticed when it
is read (download, retry or `verify`), which marks the row failed and closes readiness.
Self-hosted installs leave it off and are ready with an empty curated workspace.

Repair of a lost or altered curated original: `reset --confirm` (or delete the row and
`seed`). Retry refuses both cases by design.
