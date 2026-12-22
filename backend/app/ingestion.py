"""Upload intake: bounded spool, hash, content checks, reservation, store and retry."""

import hashlib
import tempfile
import zipfile
from dataclasses import dataclass
from typing import BinaryIO
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Engine

from app.constants import GENERAL_KINDS, MEDIA_TYPES
from app.errors import ApiError
from app.models import Document, SourceFragment
from app.policies.deployment_policy import admit_upload, calculate_expiration
from app.security import contains_unsafe_text
from app.settings import Settings
from app.storage import (
    ObjectNotFound,
    ObjectStore,
    StorageUnavailable,
    new_object_key,
)
from app.workflow import OperationBusy, workspace_operation

CHUNK_BYTES = 64 * 1024
ZIP_MARKERS = {
    "word": "word/document.xml",
    "spreadsheet": "xl/workbook.xml",
    "inventory_xlsx": "xl/workbook.xml",
}


@dataclass(frozen=True)
class UploadResult:
    document_id: UUID
    status: str
    duplicate: bool


def spool_upload(stream: BinaryIO, max_bytes: int) -> tuple[BinaryIO, str, int]:
    """Copy to a bounded temp file while hashing. Raises 413 past `max_bytes`."""
    spool = tempfile.SpooledTemporaryFile(max_size=CHUNK_BYTES * 16)
    digest, size = hashlib.sha256(), 0
    try:
        while chunk := stream.read(CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                raise ApiError(413, "payload_too_large", "File too large")
            digest.update(chunk)
            spool.write(chunk)
    except BaseException:
        spool.close()
        raise
    return spool, digest.hexdigest(), size


def check_content(spool: BinaryIO, kind: str, max_entries: int) -> None:
    """422 `invalid_content` unless the bytes match the declared kind."""
    spool.seek(0)
    head = spool.read(CHUNK_BYTES).lstrip(b"\xef\xbb\xbf \t\r\n")
    if kind == "pdf":
        ok = head.startswith(b"%PDF-")
    elif kind in ZIP_MARKERS:
        spool.seek(0)
        try:
            with zipfile.ZipFile(spool) as archive:
                names = archive.namelist()
                ok = len(names) <= max_entries and ZIP_MARKERS[kind] in names
        except zipfile.BadZipFile:
            ok = False
    elif kind == "network_xml":
        ok = head.startswith(b"<")
    elif kind == "findings_json":
        ok = head[:1] in (b"{", b"[")
    elif kind in ("text", "policy_yaml"):
        spool.seek(0)
        try:
            ok = not contains_unsafe_text(spool.read().decode("utf-8"))
        except UnicodeDecodeError:
            ok = False
    else:
        ok = False
    spool.seek(0)
    if not ok:
        raise ApiError(422, "invalid_content", "File content does not match its type")


def _update(connection, document_id: UUID, **values) -> None:
    connection.execute(
        sa.update(Document)
        .where(Document.id == document_id)
        .values(updated_at=sa.func.now(), **values)
    )


def mark_unusable(operation, doc, missing: bool) -> None:
    """One UPDATE for a lost or corrupt original. Clears the index and vectors."""
    with operation.transaction() as connection:
        _update(
            connection,
            doc.id,
            status="failed",
            object_state="missing" if missing else "stored",
            index_status="pending"
            if doc.document_kind in GENERAL_KINDS
            else "not_applicable",
            embedding_profile=None,
            error_code="object_missing" if missing else "object_corrupt",
        )
        connection.execute(
            sa.update(SourceFragment)
            .where(SourceFragment.document_id == doc.id)
            .values(embedding=None)
        )


def read_original(operation, store: ObjectStore, doc) -> bytes:
    """Bytes that match the stored size and hash. Confirmed loss marks the row, 409.

    A storage error is ambiguous: 503 and nothing changes.
    """
    try:
        data = store.get(doc.storage_key)
    except ObjectNotFound:
        data = None
    except StorageUnavailable:
        raise ApiError(503, "unavailable", "Storage unavailable") from None
    if (
        data is not None
        and len(data) == doc.size_bytes
        and hashlib.sha256(data).hexdigest() == doc.sha256
    ):
        return data
    missing = data is None
    mark_unusable(operation, doc, missing)
    raise ApiError(
        409,
        "object_missing" if missing else "object_corrupt",
        "Stored original is unusable",
        {"document_id": str(doc.id)},
    )


def _busy() -> ApiError:
    return ApiError(409, "operation_busy", "Another operation is running")


def upload_document(
    engine: Engine,
    store: ObjectStore,
    settings: Settings,
    workspace_id: UUID,
    kind: str,
    filename: str,
    stream: BinaryIO,
    owner: tuple[UUID, str] | None = None,
) -> UploadResult:
    """Reserve a durable row before the object PUT.

    `owner` is the visitor's `(user_id, consent_version)` for a personal upload. It
    is charged and capped by the deployment policy and gets an expiry.
    """
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if (
        kind not in MEDIA_TYPES
        or not 1 <= len(name) <= 255
        or contains_unsafe_text(name)
    ):
        raise ApiError(422, "invalid_request", "Invalid kind or filename")
    scope = "personal" if owner else "curated"
    personal_columns = (
        {
            "expires_at": calculate_expiration(settings),
            "consented_at": sa.func.now(),
            "consent_version": owner[1],
        }
        if owner
        else {}
    )
    spool, sha256, size = spool_upload(stream, settings.max_upload_bytes)
    try:
        if size == 0:
            raise ApiError(422, "invalid_content", "File is empty")
        check_content(spool, kind, settings.max_archive_entries)
        data = spool.read()
    finally:
        spool.close()
    try:
        with workspace_operation(
            engine, workspace_id, settings.max_concurrent_operations
        ) as operation:
            with operation.transaction() as connection:
                if owner:
                    admit_upload(connection, settings, owner[0], workspace_id, sha256)
                existing = connection.execute(
                    sa.select(Document.id, Document.document_kind, Document.status)
                    .where(Document.workspace_id == workspace_id)
                    .where(Document.sha256 == sha256)
                ).first()
                if existing and existing.document_kind != kind:
                    raise ApiError(
                        409,
                        "kind_mismatch",
                        "Same file already uploaded as another kind",
                        {"document_id": str(existing.id)},
                    )
                if existing:
                    return UploadResult(existing.id, existing.status, True)
                document_id = uuid4()
                connection.execute(
                    sa.insert(Document).values(
                        id=document_id,
                        workspace_id=workspace_id,
                        workspace_kind=scope,
                        filename=name,
                        media_type=MEDIA_TYPES[kind],
                        document_kind=kind,
                        sha256=sha256,
                        size_bytes=size,
                        storage_key=(key := new_object_key(scope, workspace_id)),
                        object_state="uncertain",
                        status="reserved",
                        index_status="pending"
                        if kind in GENERAL_KINDS
                        else "not_applicable",
                        **personal_columns,
                    )
                )
            try:
                store.put(key, data)
            except StorageUnavailable:
                with operation.transaction() as connection:
                    _update(
                        connection,
                        document_id,
                        status="failed",
                        error_code="storage_unavailable",
                    )
                raise ApiError(
                    503,
                    "unavailable",
                    "Storage unavailable",
                    {"document_id": str(document_id), "status": "failed"},
                ) from None
            with operation.transaction() as connection:
                _update(
                    connection,
                    document_id,
                    status="processing",
                    object_state="stored",
                )
            return UploadResult(document_id, "processing", False)
    except OperationBusy:
        raise _busy() from None


def retry_upload(
    engine: Engine, store: ObjectStore, settings: Settings, document_id: UUID
) -> UploadResult:
    """Resume an unconfirmed or failed upload only after the stored bytes match size and hash."""
    with engine.connect() as connection:
        row = connection.execute(
            sa.select(Document.workspace_id).where(Document.id == document_id)
        ).first()
    if not row:
        raise ApiError(404, "not_found", "Document not found")
    try:
        with workspace_operation(
            engine, row.workspace_id, settings.max_concurrent_operations
        ) as operation:
            with operation.transaction() as connection:
                doc = connection.execute(
                    sa.select(Document).where(Document.id == document_id)
                ).first()
                has_fragments = connection.execute(
                    sa.select(
                        sa.exists().where(SourceFragment.document_id == document_id)
                    )
                ).scalar_one()
            if (
                not doc
                or has_fragments
                or doc.status not in ("reserved", "failed")
                or doc.object_state == "missing"
            ):
                raise ApiError(409, "wrong_state", "Document cannot be retried")
            read_original(operation, store, doc)
            with operation.transaction() as connection:
                _update(
                    connection,
                    document_id,
                    status="processing",
                    object_state="stored",
                    error_code=None,
                    error_detail=None,
                )
            return UploadResult(document_id, "processing", False)
    except OperationBusy:
        raise _busy() from None
