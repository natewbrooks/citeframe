"""Document routes, recovery and seed against real PostgreSQL."""

import hashlib
import io
import json

import pytest
import sqlalchemy as sa
from app.main import create_app
from app.models import Document, SourceFragment
from app.persistence import recover_stale, retry_document
from app.seed import seed_curated
from app.settings import load_settings
from app.storage import LocalObjectStore, StorageUnavailable
from fastapi.testclient import TestClient
from tests.samples import POLICY, findings, inventory, network

ADMIN = {"authorization": "Bearer tok"}


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


@pytest.fixture
def store(tmp_path):
    return LocalObjectStore(tmp_path)


def build(database_url, store, **extra):
    settings = load_settings(
        {
            "DATABASE_URL": database_url,
            "ADMIN_API_ENABLED": "true",
            "ADMIN_TOKEN": "tok",
            **extra,
        }
    )
    application = create_app(settings)
    application.state.store = store
    return TestClient(application, raise_server_exceptions=False)


@pytest.fixture
def client(database_url, migrated_database, store):
    return build(database_url, store)


def post(client, kind, data, headers=ADMIN):
    return client.post(
        "/api/v1/documents",
        data={"kind": kind},
        files={"file": ("f.bin", data)},
        headers=headers,
    )


def row(engine, document_id):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(Document).where(Document.id == document_id)
        ).one()


def test_upload_read_download_and_duplicate(client, migrated_database):
    workbook = inventory("WEB-01")
    created = post(client, "inventory_xlsx", workbook)
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "ready" and body["can_retry"] is False
    assert post(client, "inventory_xlsx", workbook).status_code == 200
    listing = client.get("/api/v1/documents", headers=ADMIN).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == body["id"]
    path = f"/api/v1/documents/{body['id']}"
    assert client.get(path, headers=ADMIN).json()["document_kind"] == "inventory_xlsx"
    fragments = client.get(path + "/fragments", headers=ADMIN).json()
    assert (
        fragments["total"] == 1 and fragments["items"][0]["locator"] == "Assets!row:2"
    )
    download = client.get(path + "/download", headers=ADMIN)
    assert download.status_code == 200
    assert download.content == workbook
    assert "attachment" in download.headers["content-disposition"]


def test_rejections_and_guards(client):
    assert client.get("/api/v1/documents").status_code == 401
    assert (
        post(client, "network_xml", network("GHOST-01")).json()["error"]["code"]
        == "unmatched_host"
    )
    assert post(client, "pdf", b"not a pdf").status_code == 422
    assert post(client, "pdf", b"%PDF-1", headers={}).status_code == 401
    failed = client.get("/api/v1/documents?status=failed", headers=ADMIN).json()
    assert failed["total"] == 1 and failed["items"][0]["error_code"] == "unmatched_host"
    assert client.get("/api/v1/documents?limit=0", headers=ADMIN).status_code == 422


def test_public_reader_sees_only_ready(database_url, migrated_database, store):
    admin = build(database_url, store)
    ready = post(admin, "inventory_xlsx", inventory("WEB-01")).json()["id"]
    post(admin, "network_xml", network("GHOST-01"))
    public = build(database_url, store, PUBLIC_CURATED_ENABLED="true")
    listing = public.get("/api/v1/documents").json()
    assert [i["id"] for i in listing["items"]] == [ready]
    assert "error_code" not in listing["items"][0]
    assert public.get(f"/api/v1/documents/{ready}/fragments").status_code == 200
    assert public.get(f"/api/v1/documents/{ready}/download").status_code == 401
    assert post(public, "text", b"x", headers={}).status_code == 401
    failed = admin.get("/api/v1/documents?status=failed", headers=ADMIN)
    failed_id = failed.json()["items"][0]["id"]
    assert public.get(f"/api/v1/documents/{failed_id}").status_code == 404


def test_lost_original_fails_closed_and_clears_vectors(
    client, migrated_database, store
):
    document_id = post(client, "text", b"hello notes").json()["id"]
    with migrated_database.begin() as connection:
        connection.execute(
            sa.text(
                "UPDATE source_fragments SET embedding = "
                "(SELECT array_agg(0.1::float4) FROM generate_series(1,768))::vector "
                "WHERE document_id = :d"
            ),
            {"d": document_id},
        )
        connection.execute(
            sa.text(
                "UPDATE documents SET index_status='indexed', embedding_profile='p' "
                "WHERE id = :d"
            ),
            {"d": document_id},
        )
    saved = row(migrated_database, document_id)
    store.delete(saved.storage_key)
    response = client.get(f"/api/v1/documents/{document_id}/download", headers=ADMIN)
    assert (
        response.status_code == 409
        and response.json()["error"]["code"] == "object_missing"
    )
    lost = row(migrated_database, document_id)
    assert (lost.status, lost.object_state, lost.index_status) == (
        "failed",
        "missing",
        "pending",
    )
    assert (lost.embedding_profile, lost.error_code) == (None, "object_missing")
    with migrated_database.connect() as connection:
        assert (
            connection.execute(
                sa.select(sa.func.count()).where(
                    SourceFragment.document_id == document_id,
                    SourceFragment.embedding.is_not(None),
                )
            ).scalar_one()
            == 0
        )
    retry = client.post(f"/api/v1/documents/{document_id}/retry", headers=ADMIN)
    assert retry.status_code == 409


def test_corrupt_original_and_ambiguous_storage(client, migrated_database, store):
    document_id = post(client, "text", b"hello notes").json()["id"]
    key = row(migrated_database, document_id).storage_key
    original = store.get

    def flaky(_key):
        raise StorageUnavailable

    store.get = flaky
    path = f"/api/v1/documents/{document_id}/download"
    assert client.get(path, headers=ADMIN).status_code == 503
    assert row(migrated_database, document_id).status == "ready"
    store.get = original
    store.put(key, b"tampered!!!")
    response = client.get(path, headers=ADMIN)
    assert response.json()["error"]["code"] == "object_corrupt"
    corrupt = row(migrated_database, document_id)
    assert (corrupt.status, corrupt.object_state) == ("failed", "stored")


def test_retry_after_dependency_arrives(client, migrated_database):
    failed = post(client, "network_xml", network("WEB-01")).json()
    document_id = failed["error"]["details"]["document_id"]
    assert post(client, "inventory_xlsx", inventory("WEB-01")).status_code == 201
    retried = client.post(f"/api/v1/documents/{document_id}/retry", headers=ADMIN)
    assert retried.status_code == 200 and retried.json()["status"] == "ready"
    assert (
        client.post(f"/api/v1/documents/{document_id}/retry", headers=ADMIN).status_code
        == 409
    )


def age(engine, document_id):
    with engine.begin() as connection:
        # The trigger keeps updated_at monotonic.
        connection.execute(
            sa.text("ALTER TABLE documents DISABLE TRIGGER documents_updated_at")
        )
        connection.execute(
            sa.text(
                "UPDATE documents SET created_at = now() - interval '1 hour', "
                "updated_at = now() - interval '1 hour' WHERE id = :d"
            ),
            {"d": document_id},
        )
        connection.execute(
            sa.text("ALTER TABLE documents ENABLE TRIGGER documents_updated_at")
        )


def reserve(engine, store, kind, data, put=True):
    """Leave a row as a crash would: reserved, optionally with the object stored."""
    from app.ingestion import upload_curated_document

    class Crash(Exception):
        pass

    class Interrupted(LocalObjectStore):
        def put(self, key, payload):
            if put:
                super().put(key, payload)
            raise Crash

    with engine.connect() as connection:
        workspace = connection.execute(
            sa.text("SELECT id FROM workspaces WHERE kind='curated'")
        ).scalar_one()
    with pytest.raises(Crash):
        upload_curated_document(
            engine,
            Interrupted(store.root),
            load_settings({}),
            workspace,
            kind,
            "f",
            io.BytesIO(data),
        )
    with engine.connect() as connection:
        return connection.execute(
            sa.select(Document.id).where(
                Document.sha256 == hashlib.sha256(data).hexdigest()
            )
        ).scalar_one()


def test_stale_recovery(migrated_database, store):
    settings = load_settings({})
    stored = reserve(migrated_database, store, "text", b"stored bytes")
    absent = reserve(migrated_database, store, "text", b"absent bytes", put=False)
    fresh = reserve(migrated_database, store, "text", b"fresh bytes")
    age(migrated_database, stored)
    age(migrated_database, absent)
    recover_stale(migrated_database, store, settings)
    one = row(migrated_database, stored)
    assert (one.status, one.object_state, one.error_code) == (
        "failed",
        "stored",
        "interrupted",
    )
    two = row(migrated_database, absent)
    assert (two.status, two.object_state) == ("failed", "missing")
    assert row(migrated_database, fresh).status == "reserved"
    assert retry_document(migrated_database, store, settings, stored).status == "ready"


def test_seed_is_idempotent_and_verifies_hashes(migrated_database, store, tmp_path):
    files = {
        "findings.json": ("findings_json", findings(("WEB-01", "F-1"))),
        "inventory.xlsx": ("inventory_xlsx", inventory("WEB-01")),
        "network.xml": ("network_xml", network("WEB-01")),
        "patch-policy.yaml": ("policy_yaml", POLICY),
        "expected.json": (None, b"{}"),
    }
    directory = tmp_path / "fixtures"
    directory.mkdir()
    for name, (_, data) in files.items():
        (directory / name).write_bytes(data)
    entries = [
        {
            "path": name,
            "sha256": hashlib.sha256(data).hexdigest(),
            "document_kind": kind,
        }
        for name, (kind, data) in files.items()
    ]
    (directory / "manifest.json").write_text(json.dumps({"files": entries}))
    settings = load_settings({})
    seeded = seed_curated(migrated_database, store, settings, directory)
    assert seeded == [
        "inventory.xlsx",
        "network.xml",
        "patch-policy.yaml",
        "findings.json",
    ]
    seed_curated(migrated_database, store, settings, directory)
    with migrated_database.connect() as connection:
        statuses = connection.execute(sa.select(Document.status)).scalars().all()
    assert statuses == ["ready"] * 4
    entries[0]["sha256"] = "0" * 64
    (directory / "manifest.json").write_text(json.dumps({"files": entries}))
    with pytest.raises(ValueError):
        seed_curated(migrated_database, store, settings, directory)
