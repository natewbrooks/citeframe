"""Visitor uploads over HTTP: consent, policy caps, supported kinds and scoping."""

import datetime
import io
import zipfile

import pytest
import sqlalchemy as sa
from app.cleanup import prune_visitors, purge_due_documents, run_cleanup
from app.main import create_app
from app.models import (
    AuthSession,
    ChatSession,
    Document,
    Message,
    MessageEvidence,
    SourceFragment,
    UsageCounter,
    User,
    Workspace,
)
from app.settings import load_settings
from app.storage import LocalObjectStore, StorageUnavailable
from app.workflow import workspace_operation
from fastapi.testclient import TestClient
from tests.fakes import FakeEmbeddingProvider
from tests.pdfs import make_pdf
from tests.samples import inventory

ORIGIN = "https://app.example"
BASE = {
    "VISITOR_WORKSPACES_ENABLED": "true",
    "CURRENT_CONSENT_VERSION": "v1",
    "CONSENT_NOTICE": "notice",
    "SESSION_SECRET": "s",
    "CSRF_SECRET": "c",
    "ALLOWED_ORIGIN": ORIGIN,
    "PER_CLIENT_HOURLY_SESSIONS": "100",
}
WORD = (
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:body><w:p><w:r><w:t>Word body text</w:t></w:r></w:p></w:body></w:document>"
)


def docx() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", WORD)
    return buffer.getvalue()


FILES = {
    "a.pdf": make_pdf(["Pdf page text " * 20]),
    "a.docx": docx(),
    "a.xlsx": inventory("host-1"),
    "a.txt": b"plain text file",
}


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


@pytest.fixture
def make(database_url, migrated_database, tmp_path):
    def build(**extra):
        settings = load_settings({"DATABASE_URL": database_url, **BASE, **extra})
        application = create_app(settings)
        application.state.store = LocalObjectStore(tmp_path / "originals")
        client = TestClient(
            application, base_url="https://testserver", raise_server_exceptions=False
        )
        reply = client.post(
            "/api/v1/session",
            json={"consent_version": "v1"},
            headers={"origin": ORIGIN},
        )
        client.headers.update(
            {"origin": ORIGIN, "x-csrf-token": reply.json()["csrf_token"]}
        )
        return client, application

    return build


def send(client, name, data, version="v1"):
    return client.post(
        "/api/v1/personal/documents",
        files={"file": (name, data)},
        data={"consent_version": version},
    )


def test_every_supported_kind_uploads_with_consent_and_stays_scoped(
    make, migrated_database
):
    client, _ = make()
    other, _ = make()
    for name, data in FILES.items():
        reply = send(client, name, data)
        assert reply.status_code == 201, reply.text
        body = reply.json()
        assert body["status"] == "ready" and body["consent_current"] is True
        assert other.get(f"/api/v1/personal/documents/{body['id']}").status_code == 404
    assert client.get("/api/v1/personal/documents").json()["total"] == 4
    assert other.get("/api/v1/personal/documents").json()["total"] == 0
    with migrated_database.connect() as connection:
        rows = connection.execute(
            sa.select(
                Document.workspace_kind, Document.consent_version, Document.expires_at
            )
        ).all()
        facts = connection.execute(sa.text("SELECT count(*) FROM assets")).scalar_one()
    assert {tuple(r) for r in rows} == {("personal", "v1", None)}
    assert facts == 0


def test_per_client_hourly_upload_limit(make):
    client, _ = make(PER_CLIENT_HOURLY_UPLOADS="1")
    assert send(client, "a.txt", b"one").status_code == 201
    limited = send(client, "b.txt", b"two")
    assert limited.status_code == 429 and "retry-after" in limited.headers


def test_consent_csrf_type_and_duplicate_rules(make):
    client, _ = make()
    assert send(client, "a.txt", b"x", "old").status_code == 409
    assert send(client, "a.exe", b"x").status_code == 422
    assert send(client, "a.pdf", b"not a pdf").status_code == 422
    first = send(client, "a.txt", b"same")
    again = send(client, "a.txt", b"same")
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    client.headers["x-csrf-token"] = "bad"
    assert send(client, "b.txt", b"y").status_code == 403
    anonymous = TestClient(client.app, base_url="https://testserver")
    assert (
        anonymous.post(
            "/api/v1/personal/documents", headers={"origin": ORIGIN}
        ).status_code
        == 401
    )


def test_configured_cap_and_expiry_versus_unlimited(make, migrated_database):
    demo, _ = make(MAX_DOCUMENTS_PER_USER="2", DOCUMENT_RETENTION_HOURS="6")
    assert [send(demo, f"{n}.txt", b"file %d" % n).status_code for n in (1, 2, 3)] == [
        201,
        201,
        409,
    ]
    assert demo.get("/api/v1/personal/documents").json()["total"] == 2
    with migrated_database.connect() as connection:
        assert (
            connection.execute(
                sa.select(sa.func.count()).where(Document.expires_at.is_not(None))
            ).scalar_one()
            == 2
        )
    hosted, _ = make()
    assert all(
        send(hosted, f"{n}.txt", b"file %d" % n).status_code == 201 for n in range(5)
    )


def test_index_charges_ai_budget_and_indexes_only_own_fragments(
    make, migrated_database
):
    client, application = make(DAILY_AI_JOBS_PER_USER="1")
    document = send(client, "a.txt", b"index me").json()["id"]
    url = f"/api/v1/personal/documents/{document}/index"
    application.state.embedder = FakeEmbeddingProvider()
    assert client.post(url).status_code == 503
    application.state.settings = application.state.settings.model_copy(
        update={
            "gemini_api_key": "k",
            "generation_model": "g",
            "embedding_model": "e",
        }
    )
    reply = client.post(url)
    assert reply.status_code == 200 and reply.json()["index_status"] == "indexed"
    assert client.post(url).status_code == 429
    with migrated_database.connect() as connection:
        embedded = connection.execute(
            sa.select(sa.func.count()).where(SourceFragment.embedding.is_not(None))
        ).scalar_one()
    assert embedded == 1
    stranger, _ = make()
    assert stranger.post(url).status_code == 404


def chat(engine, workspace, file_ids=(), fragment=None):
    """A one-turn chat that submitted `file_ids` and cited `fragment`."""
    with engine.begin() as connection:
        session = connection.execute(
            sa.insert(ChatSession)
            .values(workspace_id=workspace, workspace_kind="personal", title="t")
            .returning(ChatSession.id)
        ).scalar_one()
        ids = [
            connection.execute(
                sa.insert(Message)
                .values(
                    workspace_id=workspace,
                    session_id=session,
                    sequence=n,
                    role=role,
                    content="c",
                    query_context={"file_ids": [str(f) for f in file_ids]},
                )
                .returning(Message.id)
            ).scalar_one()
            for n, role in ((1, "user"), (2, "assistant"))
        ]
        if fragment:
            connection.execute(
                sa.insert(MessageEvidence).values(
                    message_id=ids[1],
                    fragment_id=fragment,
                    workspace_id=workspace,
                    fragment_workspace_id=workspace,
                    fragment_workspace_kind="personal",
                    citation_order=1,
                )
            )
    return session


def count(engine, table):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(sa.func.count()).select_from(table)
        ).scalar_one()


class FlakyStore(LocalObjectStore):
    fail = True

    def delete(self, key):
        if self.fail:
            raise StorageUnavailable
        return super().delete(key)


def test_delete_frees_capacity_and_resets_index_state(make, migrated_database):
    client, application = make(MAX_DOCUMENTS_PER_USER="2")
    application.state.embedder = FakeEmbeddingProvider()
    pdf = send(client, "a.pdf", FILES["a.pdf"]).json()["id"]
    failed = send(client, "b.txt", b"later failed").json()["id"]
    with migrated_database.begin() as connection:
        connection.execute(
            sa.update(Document)
            .where(Document.id == failed)
            .values(status="failed", index_status="pending")
        )
    assert send(client, "c.txt", b"third").status_code == 409
    for document in (pdf, failed):
        reply = client.delete(f"/api/v1/personal/documents/{document}")
        assert reply.status_code == 204
        assert client.get(f"/api/v1/personal/documents/{document}").status_code == 404
    assert count(migrated_database, Document) == 0
    assert count(migrated_database, SourceFragment) == 0
    assert list((application.state.store.root).rglob("*")) == [
        p for p in application.state.store.root.rglob("*") if p.is_dir()
    ]
    assert send(client, "c.txt", b"third").status_code == 201


def test_delete_removes_only_chats_that_used_the_file_even_if_storage_fails(
    make, migrated_database, tmp_path
):
    client, application = make()
    application.state.store = store = FlakyStore(tmp_path / "flaky")
    stranger, _ = make()
    keep_doc = send(client, "k.txt", b"keep me").json()["id"]
    doc = send(client, "d.txt", b"delete me").json()["id"]
    with migrated_database.connect() as connection:
        workspace = connection.execute(
            sa.select(Document.workspace_id).where(Document.id == doc)
        ).scalar_one()
        fragment = connection.execute(
            sa.select(SourceFragment.id).where(SourceFragment.document_id == doc)
        ).scalar_one()
    by_id = chat(migrated_database, workspace, [doc])
    by_citation = chat(migrated_database, workspace, [], fragment)
    survivor = chat(migrated_database, workspace, [keep_doc])
    url = f"/api/v1/personal/documents/{doc}"
    assert stranger.delete(url).status_code == 404
    assert client.delete(url).status_code == 503
    with migrated_database.connect() as connection:
        left = set(connection.execute(sa.select(ChatSession.id)).scalars())
        row = connection.execute(sa.select(Document).where(Document.id == doc)).one()
    assert left == {survivor} and by_id not in left and by_citation not in left
    assert (row.status, row.index_status, row.embedding_profile) == (
        "deleting",
        "pending",
        None,
    )
    assert client.get(url).json() == {
        "id": doc,
        "status": "deleting",
        "can_delete": True,
    }
    store.fail = False
    assert client.delete(url).status_code == 204
    assert count(migrated_database, Document) == 1


def test_expired_file_can_be_deleted(make, migrated_database):
    client, _ = make(DOCUMENT_RETENTION_HOURS="6")
    doc = send(client, "e.txt", b"old").json()["id"]
    with migrated_database.begin() as connection:
        connection.execute(
            sa.update(Document).values(
                created_at=sa.func.now() - sa.text("interval '2 hours'"),
                expires_at=sa.func.now() - sa.text("interval '1 hour'"),
            )
        )
    url = f"/api/v1/personal/documents/{doc}"
    assert client.get(url).json()["status"] == "expired"
    assert client.delete(url).status_code == 204


def backdate(engine, where, **interval):
    with engine.begin() as connection:
        connection.execute(sa.update(Document).where(where).values(**interval))


EXPIRED = dict(
    created_at=sa.func.now() - sa.text("interval '2 hours'"),
    expires_at=sa.func.now() - sa.text("interval '1 hour'"),
)


def test_cleanup_purges_only_expired_personal_files_and_their_chats(
    make, migrated_database
):
    client, application = make()
    settings, store = application.state.settings, application.state.store
    old = send(client, "o.txt", b"old").json()["id"]
    fresh = send(client, "f.txt", b"fresh").json()["id"]
    with migrated_database.connect() as connection:
        workspace = connection.execute(
            sa.select(Document.workspace_id).limit(1)
        ).scalar_one()
    chat(migrated_database, workspace, [old])
    backdate(migrated_database, Document.id == old, **EXPIRED)
    assert purge_due_documents(migrated_database, store, settings) == 1
    with migrated_database.connect() as connection:
        left = set(connection.execute(sa.select(Document.id)).scalars())
    assert {str(i) for i in left} == {fresh}
    assert count(migrated_database, ChatSession) == 0


def test_cleanup_skips_busy_workspace_and_retries_failed_deletes(
    make, migrated_database, tmp_path
):
    client, application = make()
    settings = application.state.settings
    application.state.store = store = FlakyStore(tmp_path / "flaky")
    doc = send(client, "o.txt", b"old").json()["id"]
    backdate(migrated_database, Document.id == doc, **EXPIRED)
    with migrated_database.connect() as connection:
        workspace = connection.execute(sa.select(Document.workspace_id)).scalar_one()
    with workspace_operation(migrated_database, workspace):
        assert purge_due_documents(migrated_database, store, settings) == 0
    assert count(migrated_database, Document) == 1
    assert purge_due_documents(migrated_database, store, settings) == 0
    assert count(migrated_database, Document) == 1
    store.fail = False
    assert purge_due_documents(migrated_database, store, settings) == 1
    assert count(migrated_database, Document) == 0


def test_self_hosted_files_without_expiry_are_never_collected(make, migrated_database):
    client, application = make()
    send(client, "k.txt", b"keep")
    run_cleanup(migrated_database, application.state.store, application.state.settings)
    assert count(migrated_database, Document) == 1


def test_cleanup_recovers_interrupted_uploads(make, migrated_database):
    client, application = make()
    doc = send(client, "p.txt", b"stuck").json()["id"]
    with migrated_database.begin() as connection:
        connection.execute(
            sa.text("ALTER TABLE documents DISABLE TRIGGER documents_updated_at")
        )
        connection.execute(
            sa.text(
                "UPDATE documents SET status='processing', created_at=now() - interval '1 day', "
                "updated_at=now() - interval '1 day'"
            )
        )
        connection.execute(
            sa.text("ALTER TABLE documents ENABLE TRIGGER documents_updated_at")
        )
    run_cleanup(migrated_database, application.state.store, application.state.settings)
    with migrated_database.connect() as connection:
        row = connection.execute(
            sa.select(Document.status, Document.error_code).where(Document.id == doc)
        ).one()
    assert tuple(row) == ("failed", "interrupted")


def test_prune_removes_idle_visitors_sessions_and_old_counters(make, migrated_database):
    keeper, _ = make()
    send(keeper, "k.txt", b"keep")
    make()
    with migrated_database.begin() as connection:
        connection.execute(
            sa.update(AuthSession).values(
                expires_at=sa.func.now() - sa.text("interval '1 minute'"),
                created_at=sa.func.now() - sa.text("interval '1 day'"),
            )
        )
        connection.execute(
            sa.insert(UsageCounter).values(
                user_id=None, usage_day=datetime.date(2020, 1, 1)
            )
        )
    result = prune_visitors(migrated_database)
    assert result["counters"] >= 1 and count(migrated_database, AuthSession) == 0
    assert (
        count(migrated_database, User) == 1 and count(migrated_database, Workspace) == 2
    )


def test_returning_visitor_expired_file_is_purged_on_session_read(
    make, migrated_database
):
    client, _ = make()
    send(client, "o.txt", b"old")
    backdate(migrated_database, Document.workspace_kind == "personal", **EXPIRED)
    assert client.get("/api/v1/session").status_code == 200
    assert count(migrated_database, Document) == 0
