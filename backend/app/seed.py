"""Seed the curated workspace from the packaged fixtures, directly against DB and store."""

import hashlib
import io
import json
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import Engine

from app.constants import SEED_ORDER
from app.ingestion import upload_curated_document
from app.persistence import import_document, recover_stale, retry_document
from app.settings import Settings
from app.storage import ObjectStore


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
        result = upload_curated_document(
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
    return [entry["path"] for entry, _ in files]
