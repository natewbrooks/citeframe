# Contributor instructions

Use Citeframe as the product name. Keep changes focused: one ticket, one PR.
Read callers and existing patterns before editing. Reuse standard libraries.
Use descriptive snake_case Python modules/functions and PascalCase classes.
Use PascalCase React components and camelCase TypeScript functions.
Keep comments short and explain only non-obvious reasons.

Never commit the private engineering plan, backlog, ERD, diagram sources,
learning notes, secrets, original customer files, or classified material.
Public migrations and concise plain-text database documentation are expected.
Never add co-author trailers to commits or PR text.

Configuration belongs in backend/app/constants.py and typed settings.py when
those modules exist. Frontend limits must come from server capabilities.
Do not hardcode portfolio limits into database integrity constraints.

Definition of done: review the diff, run relevant lint/type checks and tests,
update concise subsystem documentation, check private artifacts and secrets,
and report only validation actually performed. Never merge failing checks.
Do not claim human learning exercises or live verification were completed.
No paid provisioning, DNS changes, or provider calls without owner approval.
