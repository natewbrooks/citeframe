# Ingestion

`backend/app/ingestion.py` is the service layer for curated uploads. The public
`POST /documents` route is not wired until DI-14.

Upload order: copy the stream to a bounded temp spool while hashing (`MAX_UPLOAD_BYTES`,
413), check content against the declared kind (422 `invalid_content`), then take the
workspace lock (409 `operation_busy` if held). Under the lock an exact `(workspace, sha256)`
match returns the existing document (same kind) or 409 `kind_mismatch`. Otherwise a
`reserved/uncertain` row with a server-generated key is committed before the object PUT.
After a confirmed PUT the row becomes `processing/stored`. A failed PUT sets
`failed/uncertain` with `storage_unavailable` and returns 503 with the document ID.

Content checks: PDF magic, OOXML ZIP with the expected part (entry count capped by
`MAX_ARCHIVE_ENTRIES`), UTF-8 text without NUL, XML or JSON opening bytes. Media types
are assigned by the server from the kind, never from the client. Deeper validation
belongs to the parsers.

Retry (`retry_upload`) applies to `reserved` or `failed` rows with `uncertain` bytes.
It reads the object and requires the stored size and SHA-256 to match. Absent bytes set
`failed/missing` (`object_missing`), mismatched bytes set `failed/stored`
(`object_corrupt`), both 409 and not retryable. A storage error returns 503 and changes
nothing. A crash between PUT and the state commit leaves `reserved/uncertain`, which
retry resolves.

Multipart text fields with U+0000 or unpaired surrogates return 422 `invalid_text`.
Personal policy admission and quotas arrive with DI-S03.

Parsing (`backend/app/parsers.py`): `parse_file(kind, data, settings)` runs the parser in
a child via `run_bounded` (`PARSER_TIMEOUT_SECONDS`, `PARSER_MEMORY_BYTES` address-space
cap) and returns `Fragment(kind, locator, content)` lists. Persistence arrives with DI-13.
All parsers clean text with `security.clean_text` (drops U+0000, replaces unpaired
surrogates). Chunks use `CHUNK_CHARS` with `CHUNK_OVERLAP_CHARS` and never cross a
section. PDF locators are `page:N#chunk:M`. Page, character or chunk caps
(`MAX_PDF_PAGES`, `MAX_EXTRACTED_CHARS`, `MAX_DOCUMENT_CHUNKS`) reject the whole file.
Failures raise `ParseError` with a stable code: `too_many_pages`, `too_much_text`,
`too_many_chunks`, `encrypted`, `no_text_layer`, `invalid_file`, `parse_timeout`.

Tests: `backend/tests/unit/test_ingestion.py` and, via `make test-integration`,
`backend/tests/integration/test_upload.py`. Parsers: `test_parsers.py` (unit) and
`test_parser_text_storage.py` (integration).
