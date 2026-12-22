# Citeframe

From documents to defensible answers.

Citeframe is a portfolio project using synthetic technical documents.
Python and PostgreSQL will own validated facts and remediation calculations;
retrieval and Gemini will provide explanations with source citations.

## Status

Development scaffold and synthetic fixtures are available. No cloud deployment,
uploads or chat exist yet. Run `make dev`, open http://localhost:5173; `make stop`
stops the local stack. See [local deployment](docs/deployment.md).

## Contracts

- [Architecture](docs/architecture.md)
- [Database](docs/db.md)
- [Visitor sessions](docs/auth.md)
- [Configuration](docs/config.md) and [demo boundaries](docs/demo.md)
- [Input and output contracts](docs/contracts.md)

## Development

Use one focused branch and PR per change. Relevant tests must pass before merge.
Run the private-artifact check with `python scripts/check_private_artifacts.py`.
Run `make check` for the lint, type and unit checks that CI runs.
See [testing](docs/testing.md) for the four isolated suites.
No provider credentials are required. `make test-db` starts isolated PostgreSQL.

## Boundaries

Only synthetic, non-sensitive data belongs in this public repository.
Private design documents and personal learning notes remain outside Git.
Cloud provisioning and provider calls require separate approval.
