# Ingestion

`backend/app/ingestion.py` is the service layer for curated uploads. Routes are in
`backend/app/documents.py`.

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

Retry (`retry_upload`) applies to `reserved` or `failed` rows without fragments whose
bytes are not known missing. It reads the object and requires the stored size and SHA-256 to match. Absent bytes set
`failed/missing` (`object_missing`), mismatched bytes set `failed/stored`
(`object_corrupt`), both 409 and not retryable. A storage error returns 503 and changes
nothing. A crash between PUT and the state commit leaves `reserved/uncertain`, which
retry resolves.

Multipart text fields with U+0000 or unpaired surrogates return 422 `invalid_text`.
Personal policy admission and quotas arrive with DI-S03.

Parsing (`backend/app/parsers.py`): `parse_file(data, settings)` runs the parser in
a child via `run_bounded` (`PARSER_TIMEOUT_SECONDS`, `PARSER_MEMORY_BYTES` address-space
cap) and returns `Fragment(kind, locator, content)` lists.
`parse_file` detects the type from the bytes alone (never the file name): PDF, `.docx`
(by `word/document.xml`), `.pptx` (by `ppt/presentation.xml`) or text. Images, archives,
programs, password-protected files, old `.doc/.xls/.ppt`, non-UTF-8 and binary files
are refused with a helpful message. OOXML parts are read with `defusedxml` (no DTDs or
entities, `MAX_XML_DEPTH`, `MAX_XML_NODES`), bytes actually decompressed are capped by
`MAX_DECOMPRESSED_BYTES` and entries by `MAX_ARCHIVE_ENTRIES`. Macros and external
links are never read. Text decodes as UTF-8 or UTF-16 with a byte-order mark and
HTML, XML, YAML and JSON stay plain text. Locators: `section:N#chunk:M` (a heading
starts a section), `slide:N#chunk:M`, `lines:A-B`.

Spreadsheets: `.xlsx` (by `xl/workbook.xml`, `openpyxl` read-only, stored values only, so
formulas are never evaluated and macros and links never load) and CSV (text whose first
lines all split the same way on `,` `;` tab or `|`). Every sheet is read. Computed
profile fragments come first (`profile#chunk:N`: per sheet row and column counts, and per
column type, missing values, min, max, sum and average for numbers, most common text).
Then about 20 rows per chunk with the header repeated (`Sheet1!rows:21-40`, real row
numbers, CSV sheet is `csv`). Without a text-only first row, columns are named
`column N`. Cells and lines are clipped to half of `CHUNK_CHARS`. Rows, columns or cells
past `MAX_SPREADSHEET_ROWS`, `MAX_SPREADSHEET_COLUMNS` or `MAX_SPREADSHEET_CELLS` refuse
the whole file (`spreadsheet_too_large`) and declared sheet dimensions are ignored.
All parsers clean text with `security.clean_text` (drops U+0000, replaces unpaired
surrogates). Chunks use `CHUNK_CHARS` with `CHUNK_OVERLAP_CHARS` and never cross a
section. PDF locators are `page:N#chunk:M`. Page, character or chunk caps
(`MAX_PDF_PAGES`, `MAX_EXTRACTED_CHARS`, `MAX_DOCUMENT_CHUNKS`) reject the whole file.
Failures raise `ParseError` with a stable code: `too_many_pages`, `too_much_text`,
`too_many_chunks`, `encrypted`, `no_text_layer`, `invalid_file`, `parse_timeout`,
`spreadsheet_too_large`, `archive_too_large`, `unsafe_xml`, `xml_too_complex`, `unsupported_*`, `empty`.

Curated sample parsers (`backend/app/curated.py`): `parse_curated(kind, data, settings)`
runs a strict parser for a known kind (never sniffed) in the same bounded child and
returns `Curated(records, fragments)` with one fragment per record. Hostnames and finding
codes share `normalize_key` (trim, uppercase, pattern from `constants.KEY_PATTERNS`).
Errors: `invalid_schema`, `invalid_record` (message starts with the locator),
`duplicate_record`, `unsafe_workbook`, `empty`. `inventory_xlsx`: sheet `Assets`, exact
header `hostname, environment, owner, os`, locators `Assets!row:N`. Every zip part is
decompressed against `MAX_DECOMPRESSED_BYTES` first, macros, external links and formulas
are refused, and rows are capped by `MAX_SPREADSHEET_ROWS` for every curated kind.
`network_xml`: `<network>` of `<asset hostname segment externally_accessible/>`, exact
attributes, no text or children, boolean only `true` or `false`, locators
`/network/asset[N]`. Read with `defusedxml` (DTDs and entities refused, `unsafe_xml`),
`MAX_XML_DEPTH`, `MAX_XML_NODES` and `MAX_DECOMPRESSED_BYTES` for the file size.
`findings_json`: array of objects with exactly `finding_code, hostname, title, severity,
discovered_on, status`. Duplicate object names, `NaN`/`Infinity`, U+0000 and unpaired
surrogates are refused. Dates are `YYYY-MM-DD` within 1900 to 2100. Locators are
zero-based JSON pointers (`/3`). One finding per host and code.
`policy_yaml`: `rules` mapping of severity to a whole number of days from 1 to 3650
(booleans, floats and strings are refused). A `yaml.SafeLoader` subclass (`PyYAML`)
rejects anchors, aliases, explicit tags (`unsafe_yaml`), duplicate or non-string keys,
merge keys and multiple documents, and caps depth and nodes with `MAX_XML_DEPTH` and
`MAX_XML_NODES` (`yaml_too_complex`). Locators are `rules.<severity>`.

Import (`backend/app/persistence.py`): `import_document` takes a `processing/stored`
document under the workspace lock, re-reads the original (size and hash must match,
else the lost or corrupt transition below), parses outside any transaction, then writes
fragments, canonical facts and `status=ready` in one transaction. Any parse or rule
failure rolls that back and sets `failed` with `error_code` and a short `error_detail`
(422, or 409 `canonical_conflict`), so a rejected file leaves no rows. General kinds
store fragments only (`pdf_text`, `word_text`, `sheet_rows`, `text_block`). Curated kinds
join to inventory by normalized hostname: `unmatched_host` fails network and findings
files that arrive before or without their hosts. A key already stored from another file
(hostname, finding per host and code, policy severity) is `canonical_conflict`, even if
the values match. Earlier successful files are never rolled back.
A lost or corrupt original (`mark_unusable`) is one UPDATE to `failed` with
`object_missing` or `object_corrupt`, index reset to pending where applicable and
vectors cleared. Fragments and facts stay.

Recovery (`recover_stale`): `reserved` or `processing` rows older than
`OPERATION_TIMEOUT_SECONDS` (database time) become `failed` with `interrupted` under the
workspace lock. A reserved row's object is probed by size and hash first, so absent or
altered bytes become `failed/missing` or `failed/stored` (`object_corrupt`), and a storage
error leaves the row untouched. `retry_document` (retry then import) resumes them. No
scheduler yet: operator commands and DI-S05A call it.

Seed (`backend/app/seed.py`): `seed_curated(engine, store, settings, directory)` checks each
manifest hash, then ingests the kinded files in dependency order (inventory, network,
policy, findings, pdf) through the same upload and import services, directly against the
database and store. The `app.operator` commands wrap it (see the runbook). It is idempotent, makes no network calls and retries failed rows.
 and, via `make test-integration`,
`backend/tests/integration/test_upload.py`. Parsers: `test_parsers.py`, `test_office_text_parsers.py` (unit) and
`test_parser_text_storage.py` and `test_import.py` (integration).
