# Citeframe

From documents to defensible answers.

Citeframe is a portfolio project using synthetic technical documents.
Python and PostgreSQL will own validated facts and remediation calculations;
retrieval and Gemini will provide explanations with source citations.

## Status

Foundation work is in progress. There is no running application or deployment.
The repository does not yet offer uploads, chat, or a user interface.

## Contracts

- [Architecture](docs/architecture.md)
- [Database](docs/db.md)
- [Input and output contracts](docs/contracts.md)

## Development

Use one focused branch and PR per change. Relevant tests must pass before merge.
Run the private-artifact check with `python scripts/check_private_artifacts.py`.
No provider credentials are required for repository checks.

## Boundaries

Only synthetic, non-sensitive data belongs in this public repository.
Private design documents and personal learning notes remain outside Git.
Cloud provisioning and provider calls require separate approval.
