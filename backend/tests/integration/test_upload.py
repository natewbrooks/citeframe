"""Upload reservation order, duplicates and recovery against real PostgreSQL."""

import hashlib
import io
import os

import pytest
import sqlalchemy as sa
from app.errors import ApiError
from app.ingestion import retry_upload, upload_curated_document
from app.models import Document
from app.settings import load_settings
from app.storage import LocalObjectStore, StorageUnavailable
from app.workflow import workspace_operation

SETTINGS = load_settings({})


@pytest.fixture
def workspace(migrated_database):
    with migrated_database.connect() as connection:
        return connection.execute(
            sa.text("SELECT id FROM workspaces WHERE kind='curated'")
        ).scalar_one()


@pytest.fixture
def store(tmp_path):
    return LocalObjectStore(tmp_path)


def pdf():
    return b"%PDF-1.7 " + os.urandom(16).hex().encode()


def upload(engine, store, workspace, data, kind="pdf"):
    return upload_curated_document(
        engine, store, SETTINGS, workspace, kind, "a.pdf", io.BytesIO(data)
    )


def row(engine, document_id):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(Document).where(Document.id == document_id)
        ).one()


class SeenStore(LocalObjectStore):
    """Records the committed row state visible at PUT time."""

    def __init__(self, root, engine, fail=False):
        super().__init__(root)
        self.engine, self.fail, self.seen = engine, fail, None

    def put(self, key, data):
        with self.engine.connect() as connection:
            self.seen = connection.execute(
                sa.select(Document.status, Document.object_state).where(
                    Document.storage_key == key
                )
            ).one()
        if self.fail:
            raise StorageUnavailable
        super().put(key, data)


def test_reservation_commits_before_put_then_stored(
    migrated_database, workspace, tmp_path
):
    store = SeenStore(tmp_path, migrated_database)
    data = pdf()
    result = upload(migrated_database, store, workspace, data)
    assert tuple(store.seen) == ("reserved", "uncertain")
    saved = row(migrated_database, result.document_id)
    assert (saved.status, saved.object_state) == ("processing", "stored")
    assert saved.sha256 == hashlib.sha256(data).hexdigest()
    assert saved.storage_key.startswith("curated/") and "a.pdf" not in saved.storage_key
    assert store.get(saved.storage_key) == data


def test_duplicate_returns_same_id_and_kind_mismatch_conflicts(
    migrated_database, workspace, store
):
    data = pdf()
    first = upload(migrated_database, store, workspace, data)
    again = upload(migrated_database, store, workspace, data)
    assert again.document_id == first.document_id and again.duplicate
    with pytest.raises(ApiError) as error:
        upload(migrated_database, store, workspace, data, kind="text")
    assert error.value.status_code == 409 and error.value.code == "kind_mismatch"


def test_put_failure_is_safe_and_retry_verifies_bytes(
    migrated_database, workspace, tmp_path
):
    data = pdf()
    failing = SeenStore(tmp_path, migrated_database, fail=True)
    with pytest.raises(ApiError) as error:
        upload(migrated_database, failing, workspace, data)
    assert error.value.status_code == 503
    document_id = error.value.details["document_id"]
    failed = row(migrated_database, document_id)
    assert (failed.status, failed.object_state, failed.error_code) == (
        "failed",
        "uncertain",
        "storage_unavailable",
    )
    # Bytes never arrived: retry marks missing and refuses.
    with pytest.raises(ApiError) as error:
        retry_upload(
            migrated_database, LocalObjectStore(tmp_path), SETTINGS, document_id
        )
    assert error.value.code == "object_missing"
    assert row(migrated_database, document_id).object_state == "missing"


def test_retry_after_put_before_state_commit(migrated_database, workspace, tmp_path):
    data = pdf()
    store = LocalObjectStore(tmp_path)
    original = LocalObjectStore.put

    class Crash(Exception):
        pass

    def crashing_put(self, key, payload):
        original(self, key, payload)
        raise Crash

    store.put = crashing_put.__get__(store)
    with pytest.raises(Crash):
        upload(migrated_database, store, workspace, data)
    with migrated_database.connect() as connection:
        stuck = connection.execute(
            sa.select(Document).where(
                Document.sha256 == hashlib.sha256(data).hexdigest()
            )
        ).one()
    assert (stuck.status, stuck.object_state) == ("reserved", "uncertain")
    result = retry_upload(
        migrated_database, LocalObjectStore(tmp_path), SETTINGS, stuck.id
    )
    assert row(migrated_database, result.document_id).status == "processing"
    with pytest.raises(ApiError) as error:
        retry_upload(migrated_database, LocalObjectStore(tmp_path), SETTINGS, stuck.id)
    assert error.value.code == "wrong_state"


def test_retry_refuses_corrupt_bytes(migrated_database, workspace, tmp_path):
    data = pdf()
    failing = SeenStore(tmp_path, migrated_database, fail=True)
    with pytest.raises(ApiError) as error:
        upload(migrated_database, failing, workspace, data)
    document_id = error.value.details["document_id"]
    LocalObjectStore(tmp_path).put(
        row(migrated_database, document_id).storage_key, b"tampered"
    )
    with pytest.raises(ApiError) as error:
        retry_upload(
            migrated_database, LocalObjectStore(tmp_path), SETTINGS, document_id
        )
    assert error.value.code == "object_corrupt"
    assert row(migrated_database, document_id).object_state == "stored"


def test_busy_workspace_returns_conflict(migrated_database, workspace, store):
    with workspace_operation(migrated_database, workspace):
        with pytest.raises(ApiError) as error:
            upload(migrated_database, store, workspace, pdf())
    assert error.value.code == "operation_busy"
