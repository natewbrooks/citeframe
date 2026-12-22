"""Visitor uploads over HTTP: consent, policy caps, supported kinds and scoping."""

import io
import zipfile

import pytest
import sqlalchemy as sa
from app.main import create_app
from app.models import Document, SourceFragment
from app.settings import load_settings
from app.storage import LocalObjectStore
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
