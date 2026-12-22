# Object storage

Original files live behind `ObjectStore` in `backend/app/storage.py`:
`put`, `get`, `head`, `delete` and paginated `list`. `LocalObjectStore` writes under
`LOCAL_STORAGE_PATH` (the `originals` volume in Compose) with an atomic temp file
rename. `STORAGE_BACKEND=s3` selects `S3ObjectStore` (boto3, path-style addressing),
which needs an HTTPS `S3_ENDPOINT`, `S3_REGION`, `S3_BUCKET` and credentials. It uses
`STORAGE_TIMEOUT_SECONDS` for connect/read and `STORAGE_MAX_RETRIES` extra attempts.
`list` accepts a limit of 1 to 1000. S3 deletes are idempotent, so `delete` probes with
`head` first. Live bucket verification is separate and tests never use credentials.

Keys are server generated (`new_object_key`: scope, workspace, random ID) and match a
strict lowercase pattern, so traversal and user filenames never reach the disk path.
Display filenames are only used in `attachment_headers`, which forces a download.
Keys and paths are never returned by the API.

Absence is explicit: `head` returns `None`, `get` raises `ObjectNotFound`, and `delete`
returns `False`. Any other I/O failure raises `StorageUnavailable`, which callers must
treat as uncertain and retry, never as absent. `list` returns sorted keys after a
cursor with a `next_cursor`.

Tests: `pytest backend/tests/unit/test_storage.py`, `test_object_store_contract.py`
(one contract for both adapters, S3 over a mocked botocore transport) and, via `make test-integration`,
`test_object_storage.py`.
