# Input and output contracts

Curated ingestion accepts five synthetic sources: an Assets worksheet with
hostname/environment/owner/os; XML network observations; JSON findings;
YAML severity-to-day rules; and a searchable narrative PDF.
Inventory precedes network and findings. Policy supplies deterministic deadlines.

General visitor files become text evidence only, never canonical business facts.
The intended formats are PDF, DOCX, PPTX, XLSX, CSV and text-based files.
Unsupported, encrypted, scanned and unsafe content must fail clearly.

Host identifiers and finding codes are trimmed and uppercased. Reject invalid
values, duplicate normalized keys and unmatched hosts atomically per file.
Store original evidence and exact source location beside normalized facts.

Findings expose discovery date, due date, overdue state and provenance.
Due date is discovery plus configured severity days. Due today is not overdue.
Resolved findings have no overdue-day count; missing policy remains unknown.
Evaluation uses an explicit calendar date and the current stored snapshot.

The future API uses /api/v1, typed responses, stable pagination and structured
errors. Private access derives scope from a secure anonymous cookie, never a
caller-supplied workspace. Mutations require exact Origin and CSRF protection.
Deployment settings will distinguish self-hosted defaults from the demo policy.
The demo permits limited uploads and retention; self-hosted limits are optional.
These contracts describe intended behavior, not implemented endpoints.
