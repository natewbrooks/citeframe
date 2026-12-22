"""Parse a stored original, then persist fragments and canonical facts in one transaction."""

import datetime
import hashlib
import logging
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Connection, Engine

from app.constants import CURATED_KINDS, GENERAL_FRAGMENT_KINDS
from app.curated import parse_curated
from app.errors import ApiError
from app.ingestion import UploadResult, _busy, _update, read_original, retry_upload
from app.models import (
    Asset,
    AssetNetwork,
    Document,
    Finding,
    PolicyRule,
    SourceFragment,
)
from app.parsers import ParseError, parse_file
from app.settings import Settings
from app.storage import ObjectStore
from app.workflow import OperationBusy, workspace_operation

logger = logging.getLogger("app")


def _conflict(what: str) -> ParseError:
    return ParseError("canonical_conflict", f"{what} already exists from another file")


def _assets_by_host(connection: Connection, workspace_id: UUID, records: list[dict]):
    """Hostname to asset ID for the workspace. Unmatched hosts fail the file."""
    found = dict(
        connection.execute(
            sa.select(Asset.hostname, Asset.id)
            .where(Asset.workspace_id == workspace_id)
            .where(Asset.hostname.in_({r["hostname"] for r in records}))
        ).all()
    )
    for record in records:
        if record["hostname"] not in found:
            raise ParseError(
                "unmatched_host", f"{record['hostname']} is not in inventory"
            )
    return found


def _inventory(connection, workspace_id, records, sources):
    hosts = [r["hostname"] for r in records]
    if connection.execute(
        sa.select(Asset.id)
        .where(Asset.workspace_id == workspace_id, Asset.hostname.in_(hosts))
        .limit(1)
    ).first():
        raise _conflict("Asset")
    connection.execute(
        sa.insert(Asset),
        [
            {**r, "workspace_id": workspace_id, "source_fragment_id": s}
            for r, s in zip(records, sources)
        ],
    )


def _network(connection, workspace_id, records, sources):
    assets = _assets_by_host(connection, workspace_id, records)
    if connection.execute(
        sa.select(AssetNetwork.asset_id)
        .where(AssetNetwork.asset_id.in_(assets.values()))
        .limit(1)
    ).first():
        raise _conflict("Network observation")
    connection.execute(
        sa.insert(AssetNetwork),
        [
            {
                "workspace_id": workspace_id,
                "asset_id": assets[r["hostname"]],
                "segment": r["segment"],
                "externally_accessible": r["externally_accessible"],
                "source_fragment_id": s,
            }
            for r, s in zip(records, sources)
        ],
    )


def _findings(connection, workspace_id, records, sources):
    assets = _assets_by_host(connection, workspace_id, records)
    existing = {
        tuple(r)
        for r in connection.execute(
            sa.select(Finding.asset_id, Finding.finding_code).where(
                Finding.asset_id.in_(assets.values())
            )
        ).all()
    }
    rows = [
        {
            "workspace_id": workspace_id,
            "asset_id": assets[r["hostname"]],
            "finding_code": r["finding_code"],
            "title": r["title"],
            "severity": r["severity"],
            "discovered_on": datetime.date.fromisoformat(r["discovered_on"]),
            "status": r["status"],
            "source_fragment_id": s,
        }
        for r, s in zip(records, sources)
    ]
    if any((row["asset_id"], row["finding_code"]) in existing for row in rows):
        raise _conflict("Finding")
    connection.execute(sa.insert(Finding), rows)


def _policy(connection, workspace_id, records, sources):
    if connection.execute(
        sa.select(PolicyRule.severity)
        .where(PolicyRule.workspace_id == workspace_id)
        .where(PolicyRule.severity.in_([r["severity"] for r in records]))
        .limit(1)
    ).first():
        raise _conflict("Policy rule")
    connection.execute(
        sa.insert(PolicyRule),
        [
            {**r, "workspace_id": workspace_id, "source_fragment_id": s}
            for r, s in zip(records, sources)
        ],
    )


# Canonical kind to its fact writer. General kinds have none: fragments only.
FACT_WRITERS = {
    "inventory_xlsx": _inventory,
    "network_xml": _network,
    "findings_json": _findings,
    "policy_yaml": _policy,
}


def _fail(operation, document_id: UUID, error: ParseError) -> ApiError:
    with operation.transaction() as connection:
        _update(
            connection,
            document_id,
            status="failed",
            error_code=error.code[:80],
            error_detail=error.message[:500],
        )
    status = 409 if error.code == "canonical_conflict" else 422
    return ApiError(
        status,
        error.code,
        error.message,
        {"document_id": str(document_id), "status": "failed"},
    )


def import_document(
    engine: Engine, store: ObjectStore, settings: Settings, document_id: UUID
) -> UploadResult:
    """Parse a `processing/stored` document and mark it `ready` or `failed`.

    Fragments and facts commit with the status change or not at all.
    """
    with engine.connect() as connection:
        row = connection.execute(
            sa.select(Document.workspace_id).where(Document.id == document_id)
        ).first()
    if not row:
        raise ApiError(404, "not_found", "Document not found")
    workspace_id = row.workspace_id
    try:
        with workspace_operation(
            engine, workspace_id, settings.max_concurrent_operations
        ) as operation:
            with operation.transaction() as connection:
                doc = connection.execute(
                    sa.select(Document).where(Document.id == document_id)
                ).first()
            if not doc or doc.status != "processing" or doc.object_state != "stored":
                raise ApiError(409, "wrong_state", "Document cannot be imported")
            data = read_original(operation, store, doc)
            try:
                if doc.document_kind in CURATED_KINDS:
                    parsed = parse_curated(doc.document_kind, data, settings)
                    records, fragments = parsed.records, parsed.fragments
                else:
                    records, fragments = None, parse_file(data, settings)
                    if any(f.kind != doc.document_kind for f in fragments):
                        raise ParseError("wrong_kind", "File does not match its type")
                if not fragments:
                    raise ParseError("empty", "File has no readable text")
                fragment_kind = GENERAL_FRAGMENT_KINDS.get(doc.document_kind)
                ids = [uuid4() for _ in fragments]
                with operation.transaction() as connection:
                    connection.execute(
                        sa.insert(SourceFragment),
                        [
                            {
                                "id": fragment_id,
                                "workspace_id": workspace_id,
                                "document_id": document_id,
                                "document_kind": doc.document_kind,
                                "ordinal": ordinal,
                                "kind": fragment_kind or fragment.kind,
                                "locator": fragment.locator,
                                "content": fragment.content,
                                "text_sha256": hashlib.sha256(
                                    fragment.content.encode()
                                ).hexdigest(),
                            }
                            for ordinal, (fragment_id, fragment) in enumerate(
                                zip(ids, fragments), 1
                            )
                        ],
                    )
                    if records is not None:
                        FACT_WRITERS[doc.document_kind](
                            connection, workspace_id, records, ids
                        )
                    _update(
                        connection,
                        document_id,
                        status="ready",
                        error_code=None,
                        error_detail=None,
                    )
            except ParseError as error:
                raise _fail(operation, document_id, error) from None
            return UploadResult(document_id, "ready", False)
    except OperationBusy:
        raise _busy() from None


def retry_document(
    engine: Engine, store: ObjectStore, settings: Settings, document_id: UUID
) -> UploadResult:
    """Re-verify the stored original, then parse it again."""
    retry_upload(engine, store, settings, document_id)
    return import_document(engine, store, settings, document_id)


def recover_stale(engine: Engine, store: ObjectStore, settings: Settings) -> int:
    """Fail reserved or processing rows older than the operation deadline.

    A reserved row first has its object probed by size and hash. Rows that
    cannot be confirmed stay as they are. Returns how many rows changed.
    """
    stale = sa.select(Document.id, Document.workspace_id).where(
        Document.status.in_(("reserved", "processing")),
        Document.updated_at
        < sa.func.now()
        - sa.func.make_interval(0, 0, 0, 0, 0, 0, settings.operation_timeout_seconds),
    )
    with engine.connect() as connection:
        candidates = connection.execute(stale).all()
    changed = 0
    for document_id, workspace_id in candidates:
        try:
            with workspace_operation(
                engine, workspace_id, settings.max_concurrent_operations
            ) as operation:
                with operation.transaction() as connection:
                    doc = connection.execute(
                        stale.with_only_columns(Document).where(
                            Document.id == document_id
                        )
                    ).first()
                if not doc:
                    continue
                if doc.status == "reserved":
                    read_original(operation, store, doc)
                with operation.transaction() as connection:
                    _update(
                        connection,
                        document_id,
                        status="failed",
                        object_state="stored",
                        error_code="interrupted",
                    )
                changed += 1
        except (OperationBusy, ApiError) as error:
            logger.info("recovery skipped document=%s: %s", document_id, error)
    return changed
