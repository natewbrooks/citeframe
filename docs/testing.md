# Testing

Run from the repository root with Python 3.12, uv, Node 24 and Docker Compose.
Install locked tooling with `uv sync --project backend --frozen` and
`npm --prefix frontend ci`.

- Backend unit: `uv run --project backend --frozen pytest backend/tests -m unit`.
- Backend integration: `make test-integration`.
- Frontend unit: `npm --prefix frontend run test:unit`.
- Frontend integration: `npm --prefix frontend run test:integration`.
- Coverage: append `--cov=app --cov-report=term-missing` to backend unit tests.
- Build/type check: `npm --prefix frontend run build`.
- Python lint: `uv run --project backend --frozen ruff check --isolated --select E4,E7,E9,F,I backend/app backend/tests backend/alembic`.
- Python format: `uv run --project backend --frozen ruff format --isolated --check backend/app backend/tests backend/alembic`.

Pytest labels tests by unit/integration/live directories and rejects unknown
markers. An empty required selection fails; Vitest also fails on empty suites.
Live tests are opt-in and must never call providers from CI.
Fixture regression has separate locked tooling: install
`uv pip install --require-hashes -r requirements-fixtures.txt` in a disposable
environment, then run `python -m unittest discover -s tests -v` there.

Integration runs in a separate non-root test image against Compose's private
`test-database`, fixed test-only database/user and disposable tmpfs. Unsafe targets
are rejected before connection. No developer/production database URL is accepted.
The test schema is reset and migrated at session start; transactions roll back
per test. Temporary object directories use pytest's `tmp_path`. Migration tests
also exercise the downgrade/upgrade and compare current ORM metadata.
`make stop` removes containers without deleting persistent development volumes.

Provider fakes live only under backend/tests; they record input and return fixed
responses. They validate orchestration, not model quality. Frontend tests use
Testing Library and [MSW](https://mswjs.io/guides/integrations/node) with unhandled
network requests rejected. Separate CI jobs run all four suites, lint/types,
private-artifact checks and image/startup validation on pushes and PRs.

Document migration tests cover scoped foreign keys, consent/state checks,
vector dimensions and permitted kinds, fragment cascades, and monotonic DB-clock
updates. Three nonexpiring personal documents demonstrate there is no SQL demo cap.

Fact migration tests cover typed and workspace-scoped sources, duplicate
hostname, code and policy keys, missing assets, and blocked source deletion.

Chat migration tests cover personal-only sessions, role and sequence parity,
assistant-only citations, own or sample evidence, forged foreign workspaces,
chat cascades and fragment deletion restriction.

Workflow tests use competing real connections for workspace locks, permits, release
on error and a terminated lock connection.

Schema gate tests cover readiness failures (missing seed, stale version, missing
extension), a full downgrade and upgrade without drift, foreign key target and
type parity, and runtime role grants without DDL.

Golden evaluation (`backend/tests/integration/test_golden_eval.py`, version `GOLDEN_VERSION`):
twelve synthetic cases over the committed fixtures plus three own files (a vendor note that
conflicts with the PDF, a spreadsheet with totals, and a prompt-injection note) run through the
chat service with a concept-based fake embedder and an extractive fake generator. It reports
retrieval hit@k, citation allowlist and expected evidence, claim and evidence match, correct
refusal (including no provider call when nothing is retrieved) and deterministic facts compared
with `fixtures/expected.json`. A pass shows orchestration works. It says nothing about real
model quality, and no live evaluation is provided.

End-to-end: `make e2e` (or `e2e/run.sh demo|visitor|default`) needs Docker and Playwright's
Chromium. Each run builds the `e2e` stage of the release `Dockerfile` (same build and migrations,
real PostgreSQL with pgvector, `e2e/server.py` injecting a fake embedder and generator and a fixed
region), starts a fresh stack from `e2e/<mode>.env`, runs `frontend/e2e/<mode>.spec.ts` and removes
the stack. The release stage never contains the fakes. `demo` covers the visitor journey (samples,
two uploads, third refused, select, summarize, delete, return), isolation between two browsers, an
invalid file, a provider outage, an exhausted AI budget and an expired file (expiry is forced in
SQL). `visitor` shows a self-hosted stack keeping more than two files with no expiry, and `default`
shows the empty self-hosted stack with uploads and AI off. CI runs the three as the `e2e` job, and
`release-image.yml` separately checks that the release image starts and serves deep links.
