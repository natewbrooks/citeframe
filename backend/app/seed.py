"""Seed, verify and reset the curated workspace, directly against DB and store."""

import hashlib
import io
import json
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import Engine

from app.constants import CURATED_KINDS, SEED_ORDER
from app.curated import parse_curated
from app.errors import ApiError
from app.ingestion import upload_document
from app.models import (
    Asset,
    AssetNetwork,
    Document,
    Finding,
    PolicyRule,
    SourceFragment,
)
from app.parsers import parse_file
from app.persistence import import_document, recover_stale, retry_document
from app.settings import Settings
from app.storage import ObjectNotFound, ObjectStore, StorageUnavailable
from app.workflow import OperationBusy, workspace_operation


def curated_workspace_id(engine: Engine):
    with engine.connect() as connection:
        return connection.execute(
            sa.text("SELECT id FROM workspaces WHERE kind = 'curated'")
        ).scalar_one()


def seed_curated(
    engine: Engine, store: ObjectStore, settings: Settings, directory: Path
) -> list[str]:
    """Ingest every manifest file with a kind. Idempotent, no network or AI calls.

    Raises `ValueError` on a hash mismatch before any upload, and `ApiError`
    if a file is rejected. Returns the seeded file names in order.
    """
    manifest = json.loads((directory / "manifest.json").read_text())
    entries = sorted(
        (f for f in manifest["files"] if f["document_kind"]),
        key=lambda f: SEED_ORDER.index(f["document_kind"]),
    )
    files = []
    for entry in entries:
        data = (directory / entry["path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"{entry['path']} does not match the manifest")
        files.append((entry, data))
    workspace_id = curated_workspace_id(engine)
    recover_stale(engine, store, settings)
    for entry, data in files:
        result = upload_document(
            engine,
            store,
            settings,
            workspace_id,
            entry["document_kind"],
            Path(entry["path"]).name,
            io.BytesIO(data),
        )
        if not result.duplicate:
            import_document(engine, store, settings, result.document_id)
        elif result.status == "failed":
            retry_document(engine, store, settings, result.document_id)
        with engine.begin() as connection:
            connection.execute(
                sa.update(Document)
                .where(Document.id == result.document_id)
                .values(is_listed=entry["is_listed"])
            )
    return [entry["path"] for entry, _ in files]


COUNT_TABLES = {
    "assets": Asset,
    "network_observations": AssetNetwork,
    "findings": Finding,
    "policy_rules": PolicyRule,
}


def verify_fixtures(
    engine: Engine, settings: Settings, store: ObjectStore | None = None
) -> list[str]:
    """Problems found comparing the curated workspace to the manifest, else `[]`.

    Checks hash, kind, ready and stored state, no extra documents and canonical
    counts. With a `store` it also re-reads each original and compares fragment
    locators to a fresh parse of the packaged bytes.
    """
    directory = Path(settings.fixtures_path)
    try:
        manifest = json.loads((directory / "manifest.json").read_text())
        counts = json.loads((directory / "expected.json").read_text())["counts"]
    except (OSError, ValueError, KeyError):
        return ["fixture manifest is unreadable"]
    entries = [f for f in manifest["files"] if f["document_kind"]]
    with engine.connect() as connection:
        docs = {
            d.sha256: d
            for d in connection.execute(
                sa.select(Document).where(Document.workspace_kind == "curated")
            )
        }
        actual = {
            name: connection.execute(
                sa.select(sa.func.count()).select_from(table)
            ).scalar_one()
            for name, table in COUNT_TABLES.items()
        }
        locators = {}
        if store:
            for document_id, locator in connection.execute(
                sa.select(SourceFragment.document_id, SourceFragment.locator).where(
                    SourceFragment.document_id.in_([d.id for d in docs.values()])
                )
            ):
                locators.setdefault(document_id, []).append(locator)
    problems = []
    for entry in entries:
        doc = docs.get(entry["sha256"])
        if not doc:
            problems.append(f"{entry['path']} is not seeded")
        elif doc.document_kind != entry["document_kind"]:
            problems.append(f"{entry['path']} has the wrong kind")
        elif (doc.status, doc.object_state) != ("ready", "stored"):
            problems.append(f"{entry['path']} is {doc.status}")
        elif store:
            problems += _verify_content(
                store, settings, directory, entry, doc, locators
            )
    wanted = {entry["sha256"] for entry in entries}
    problems += [
        f"unexpected curated document {d.id}"
        for h, d in docs.items()
        if h not in wanted
    ]
    problems += [
        f"{name} is {actual[name]}, expected {count}"
        for name, count in counts.items()
        if name in actual and actual[name] != count
    ]
    return problems


def _verify_content(store, settings, directory, entry, doc, locators) -> list[str]:
    try:
        stored = store.get(doc.storage_key)
    except (ObjectNotFound, StorageUnavailable):
        return [f"{entry['path']} original is unavailable"]
    if hashlib.sha256(stored).hexdigest() != entry["sha256"]:
        return [f"{entry['path']} original is corrupt"]
    data = (directory / entry["path"]).read_bytes()
    kind = entry["document_kind"]
    parsed = (
        parse_curated(kind, data, settings).fragments
        if kind in CURATED_KINDS
        else parse_file(data, settings)
    )
    if sorted(f.locator for f in parsed) != sorted(locators.get(doc.id, [])):
        return [f"{entry['path']} fragment locators differ"]
    return []


def reset_curated(
    engine: Engine, store: ObjectStore, settings: Settings, confirm: bool
) -> int:
    """Remove all curated documents and facts. Needs explicit confirmation.

    Under the workspace lock: first delete visitor chats that cite a sample
    (the FK blocks the reset otherwise), then rows in FK order, then originals.
    Returns the number of documents removed. Run `seed_curated` afterwards.
    """
    if not confirm:
        raise ValueError("Reset requires explicit confirmation")
    workspace_id = curated_workspace_id(engine)
    try:
        with workspace_operation(
            engine, workspace_id, settings.max_concurrent_operations
        ) as operation:
            with operation.transaction() as connection:
                keys = (
                    connection.execute(
                        sa.select(Document.storage_key).where(
                            Document.workspace_id == workspace_id
                        )
                    )
                    .scalars()
                    .all()
                )
                connection.execute(
                    sa.text(
                        "DELETE FROM chat_sessions WHERE id IN (SELECT m.session_id "
                        "FROM message_evidence e JOIN messages m ON m.id = e.message_id "
                        "WHERE e.fragment_workspace_id = :workspace)"
                    ),
                    {"workspace": workspace_id},
                )
                for table in (
                    Finding,
                    AssetNetwork,
                    PolicyRule,
                    Asset,
                    SourceFragment,
                    Document,
                ):
                    connection.execute(
                        sa.delete(table).where(table.workspace_id == workspace_id)
                    )
            for key in keys:
                store.delete(key)
            return len(keys)
    except OperationBusy:
        raise ApiError(409, "operation_busy", "Another operation is running") from None
