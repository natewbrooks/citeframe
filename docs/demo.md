# Portfolio demo

The demo is an explicit server deployment profile, not a browser option.
Its configurable defaults permit two retained visitor files, six-hour file
retention and bounded upload/AI budgets. See [configuration](config.md) for
resolution rules; the UI must render effective limits returned by the server.

Only verified synthetic samples may be publicly readable. The listed samples
are assessment.pdf, findings.json and inventory.xlsx; network and policy inputs
are built-in configuration. Samples are immutable to visitors. Visitor files
must remain separate from canonical assessment records.

Free Gemini requires provider disclosure, current consent and a contact address.
Demo region exclusions cannot be removed through environment overrides.
Missing credentials leave live AI disabled; deterministic functionality must not
pretend to produce live answers. Session, regional admission and consent routes
are not implemented yet. Configuration alone does not enforce these controls.

No cloud resources or provider calls are needed for settings tests. Railway
provisioning, release and live provider verification require owner approval.
