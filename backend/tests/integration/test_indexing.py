"""Indexing and its recovery on PostgreSQL."""

import io

import pytest
import sqlalchemy as sa
from app import operator
from app.embeddings import EmbeddingError
from app.errors import ApiError
from app.indexing import index_document, recover_stale_indexing
from app.ingestion import upload_curated_document
from app.main import create_app
from app.models import Document, SourceFragment
from app.persistence import import_document
from app.settings import load_settings
from app.storage import LocalObjectStore
from fastapi.testclient import TestClient
from tests.fakes import FakeEmbeddingProvider
from tests.pdfs import make_pdf
from tests.samples import inventory


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


@pytest.fixture
def env(database_url, migrated_database, tmp_path):
    settings = load_settings(
        {
            "DATABASE_URL": database_url,
            "ADMIN_API_ENABLED": "true",
            "ADMIN_TOKEN": "tok",
            "EMBEDDING_BATCH_SIZE": "2",
        }
    )
    return migrated_database, LocalObjectStore(tmp_path), settings


def add(env, kind="pdf", data=None):
    engine, store, settings = env
    with engine.connect() as connection:
        workspace = connection.execute(
            sa.text("SELECT id FROM workspaces WHERE kind='curated'")
        ).scalar_one()
    data = data or make_pdf([f"Policy page {n} " * 40 for n in range(3)])
    result = upload_curated_document(
        engine, store, settings, workspace, kind, "f", io.BytesIO(data)
    )
    import_document(engine, store, settings, result.document_id)
    return result.document_id


def state(engine, document_id):
    with engine.connect() as connection:
        doc = connection.execute(
            sa.select(Document).where(Document.id == document_id)
        ).one()
        vectors = connection.execute(
            sa.select(SourceFragment.embedding).where(
                SourceFragment.document_id == document_id
            )
        ).all()
    return doc, [v.embedding for v in vectors]


class Failing(FakeEmbeddingProvider):
    def __init__(self, code="unavailable"):
        super().__init__()
        self.code = code

    def embed_documents(self, texts):
        raise EmbeddingError(self.code)


def test_index_sets_profile_and_every_vector_and_repeats(env):
    engine, store, settings = env
    document_id = add(env)
    provider = FakeEmbeddingProvider()
    for _ in range(2):
        index_document(engine, store, settings, provider, document_id)
        doc, vectors = state(engine, document_id)
        assert (doc.index_status, doc.embedding_profile) == (
            "indexed",
            provider.profile,
        )
        assert len(vectors) >= 2 and all(v is not None for v in vectors)


def test_failure_clears_vectors_and_profile(env):
    engine, store, settings = env
    document_id = add(env)
    index_document(engine, store, settings, FakeEmbeddingProvider(), document_id)
    with pytest.raises(ApiError) as caught:
        index_document(engine, store, settings, Failing("rate_limited"), document_id)
    assert caught.value.status_code == 429
    doc, vectors = state(engine, document_id)
    assert (doc.index_status, doc.embedding_profile, doc.error_code) == (
        "failed",
        None,
        "rate_limited",
    )
    assert all(v is None for v in vectors)


def test_bad_or_short_vectors_store_nothing(env):
    engine, store, settings = env
    document_id = add(env)

    class Short(FakeEmbeddingProvider):
        def embed_documents(self, texts):
            return super().embed_documents(texts)[:-1]

    class Zero(FakeEmbeddingProvider):
        def embed_documents(self, texts):
            return [[0.0] * 768 for _ in texts]

    for provider in (Short(), Zero()):
        with pytest.raises(ApiError):
            index_document(engine, store, settings, provider, document_id)
        doc, vectors = state(engine, document_id)
        assert doc.index_status == "failed" and doc.embedding_profile is None
        assert all(v is None for v in vectors)


def test_state_is_cleared_before_the_provider_is_called(env):
    engine, store, settings = env
    document_id = add(env)
    index_document(engine, store, settings, FakeEmbeddingProvider(), document_id)
    seen = {}

    class Spy(FakeEmbeddingProvider):
        def embed_documents(self, texts):
            doc, vectors = state(engine, document_id)
            seen.update(status=doc.index_status, profile=doc.embedding_profile)
            seen["vectors"] = vectors
            return super().embed_documents(texts)

    index_document(engine, store, settings, Spy(), document_id)
    assert seen["status"] == "indexing" and seen["profile"] is None
    assert all(v is None for v in seen["vectors"])


def test_wrong_kind_state_and_missing_rejected(env):
    engine, store, settings = env
    provider = FakeEmbeddingProvider()
    curated = add(env, "inventory_xlsx", inventory("WEB-01"))
    with pytest.raises(ApiError) as caught:
        index_document(engine, store, settings, provider, curated)
    assert caught.value.code == "wrong_state"
    document_id = add(env)
    with engine.begin() as connection:
        connection.execute(
            sa.text("UPDATE documents SET status='failed' WHERE id=:d"),
            {"d": document_id},
        )
    with pytest.raises(ApiError) as caught:
        index_document(engine, store, settings, provider, document_id)
    assert caught.value.code == "wrong_state"
    with pytest.raises(ApiError) as caught:
        index_document(engine, store, settings, provider, __import__("uuid").uuid4())
    assert caught.value.status_code == 404
    assert provider.inputs == []


def test_lost_original_is_not_indexed(env):
    engine, store, settings = env
    document_id = add(env)
    doc, _ = state(engine, document_id)
    store.delete(doc.storage_key)
    with pytest.raises(ApiError) as caught:
        index_document(engine, store, settings, FakeEmbeddingProvider(), document_id)
    assert caught.value.code == "object_missing"


def test_interrupted_indexing_recovers(env):
    engine, store, settings = env
    document_id = add(env)
    index_document(engine, store, settings, FakeEmbeddingProvider(), document_id)
    with engine.begin() as connection:
        connection.execute(
            sa.text("ALTER TABLE documents DISABLE TRIGGER documents_updated_at")
        )
        connection.execute(
            sa.text(
                "UPDATE documents SET index_status='indexing', embedding_profile=NULL, "
                "created_at = now() - interval '1 hour', "
                "updated_at = now() - interval '1 hour' WHERE id=:d"
            ),
            {"d": document_id},
        )
        connection.execute(
            sa.text("ALTER TABLE documents ENABLE TRIGGER documents_updated_at")
        )
    assert recover_stale_indexing(engine, settings) == 1
    doc, vectors = state(engine, document_id)
    assert (doc.index_status, doc.error_code) == ("failed", "interrupted")
    assert all(v is None for v in vectors)
    assert recover_stale_indexing(engine, settings) == 0


def test_admin_route(env):
    engine, store, settings = env
    document_id = add(env)
    application = create_app(settings)
    application.state.store = store
    client = TestClient(application, raise_server_exceptions=False)
    url = f"/api/v1/documents/{document_id}/index"
    assert client.post(url).status_code == 401
    admin = {"authorization": "Bearer tok"}
    assert client.post(url, headers=admin).status_code == 503
    application.state.embedder = FakeEmbeddingProvider()
    reply = client.post(url, headers=admin)
    assert reply.status_code == 200 and reply.json()["index_status"] == "indexed"


def test_operator_index_is_idempotent(env, monkeypatch, capsys):
    engine, store, settings = env
    document_id = add(env)
    provider = FakeEmbeddingProvider()
    monkeypatch.setattr(operator, "build_embedding_provider", lambda _: provider)
    assert operator.index_command(engine, store, settings) == 0
    first = state(engine, document_id)
    calls = len(provider.inputs)
    assert operator.index_command(engine, store, settings) == 0
    assert len(provider.inputs) == calls
    assert (
        state(engine, document_id)[0].index_status == "indexed" == first[0].index_status
    )
    monkeypatch.setattr(operator, "build_embedding_provider", lambda _: None)
    assert operator.index_command(engine, store, settings) == 1
