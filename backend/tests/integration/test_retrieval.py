"""Exact cosine retrieval on PostgreSQL with hand-built vectors."""

import datetime
import io
import uuid

import pytest
import sqlalchemy as sa
from app.constants import RETRIEVAL_TOP_K, VECTOR_DIMENSIONS
from app.embeddings import EmbeddingError
from app.errors import ApiError
from app.ingestion import upload_curated_document
from app.models import Document, SourceFragment
from app.persistence import import_document
from app.retrieval import search_passages
from app.settings import load_settings
from app.storage import LocalObjectStore
from tests.fakes import FakeEmbeddingProvider
from tests.pdfs import make_pdf

PROFILE = "fake/test/768"


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


@pytest.fixture
def env(database_url, migrated_database, tmp_path):
    settings = load_settings({"DATABASE_URL": database_url})
    with migrated_database.connect() as connection:
        workspace = connection.execute(
            sa.text("SELECT id FROM workspaces WHERE kind='curated'")
        ).scalar_one()
    return migrated_database, LocalObjectStore(tmp_path), settings, workspace


def unit(axis, mix=None):
    """Unit vector on `axis`, optionally blended with a second axis."""
    vector = [0.0] * VECTOR_DIMENSIONS
    vector[axis] = 1.0
    if mix:
        vector[mix[0]] = mix[1]
        norm = (1 + mix[1] ** 2) ** 0.5
        vector = [v / norm for v in vector]
    return vector


class Query(FakeEmbeddingProvider):
    profile = PROFILE

    def __init__(self, vector):
        super().__init__()
        self.query_vector = vector

    def embed_query(self, text):
        return self.query_vector


def add(env, label, vectors, profile=PROFILE, index_status="indexed"):
    """A ready PDF whose pages get the given vectors (None for no vector)."""
    engine, store, settings, workspace = env
    data = make_pdf([f"{label} page {n} " * 20 for n in range(len(vectors))])
    result = upload_curated_document(
        engine, store, settings, workspace, "pdf", label, io.BytesIO(data)
    )
    import_document(engine, store, settings, result.document_id)
    with engine.begin() as connection:
        ids = (
            connection.execute(
                sa.select(SourceFragment.id)
                .where(SourceFragment.document_id == result.document_id)
                .order_by(SourceFragment.ordinal)
            )
            .scalars()
            .all()
        )
        assert len(ids) == len(vectors)
        for fragment_id, vector in zip(ids, vectors):
            connection.execute(
                sa.update(SourceFragment)
                .where(SourceFragment.id == fragment_id)
                .values(embedding=vector)
            )
        connection.execute(
            sa.update(Document)
            .where(Document.id == result.document_id)
            .values(
                index_status=index_status,
                embedding_profile=profile if index_status == "indexed" else None,
            )
        )
    return result.document_id, ids


def search(env, vector, docs, **extra):
    engine, _, settings, workspace = env
    return search_passages(
        engine, settings, Query(vector), "q", docs, extra.get("workspaces", [workspace])
    )


def test_ranks_by_cosine_and_ties_by_id(env):
    doc, ids = add(env, "a", [unit(1), unit(0, (1, 0.5)), unit(0), unit(0)])
    got = search(env, unit(0), [doc])
    assert got[0].similarity == pytest.approx(1)
    assert [p.fragment_id for p in got[:2]] == sorted(ids[2:])
    assert got[2].fragment_id == ids[1]
    assert ids[0] not in [p.fragment_id for p in got]
    assert got[0].filename == "a" and got[0].locator.startswith("page:")


def test_left_out_irrelevant_failed_and_wrong_profile_are_excluded(env):
    kept, _ = add(env, "kept", [unit(0)])
    left_out, _ = add(env, "left", [unit(0)])
    irrelevant, _ = add(env, "irrelevant", [unit(5)])
    failed, _ = add(env, "failed", [None], index_status="failed")
    stale, _ = add(env, "stale", [unit(0)], profile="old/profile")
    got = search(env, unit(0), [kept, irrelevant, failed, stale])
    assert {p.document_id for p in got} == {kept}
    assert left_out not in {p.document_id for p in got}
    assert search(env, unit(0), []) == []


def test_every_relevant_file_is_represented_beyond_top_k(env):
    big, _ = add(env, "big", [unit(0)] * (RETRIEVAL_TOP_K + 2))
    small, small_ids = add(env, "small", [unit(0, (1, 1.0))])
    got = search(env, unit(0), [big, small])
    assert len(got) == RETRIEVAL_TOP_K + 1
    assert small_ids[0] in [p.fragment_id for p in got]


def personal(engine, consent, expires):
    """An indexed personal PDF with one vector, inserted directly."""
    user, workspace, document = (uuid.uuid4() for _ in range(3))
    with engine.begin() as connection:
        connection.execute(sa.text("INSERT INTO users (id) VALUES (:u)"), {"u": user})
        connection.execute(
            sa.text(
                "INSERT INTO workspaces (id, kind, owner_user_id) VALUES (:w, 'personal', :u)"
            ),
            {"w": workspace, "u": user},
        )
        connection.execute(
            sa.insert(Document).values(
                id=document,
                workspace_id=workspace,
                workspace_kind="personal",
                filename="mine.pdf",
                media_type="application/pdf",
                document_kind="pdf",
                sha256="a" * 64,
                size_bytes=1,
                storage_key=f"personal/{document}",
                object_state="stored",
                status="ready",
                index_status="indexed",
                embedding_profile=PROFILE,
                consented_at=sa.func.now(),
                consent_version=consent,
                expires_at=expires,
            )
        )
        connection.execute(
            sa.insert(SourceFragment).values(
                workspace_id=workspace,
                document_id=document,
                document_kind="pdf",
                ordinal=1,
                kind="pdf_text",
                locator="page:1#chunk:1",
                content="text",
                text_sha256="b" * 64,
                embedding=unit(0),
            )
        )
    return document, workspace


def test_personal_consent_expiry_and_workspace(env):
    engine, _, _, curated = env
    settings = load_settings(
        {
            "DATABASE_URL": engine.url.render_as_string(hide_password=False),
            "CURRENT_CONSENT_VERSION": "v1",
        }
    )
    now = datetime.datetime.now(datetime.UTC)
    hour = datetime.timedelta(hours=1)
    cases = {
        "current": ("v1", None, True),
        "future": ("v1", now + hour, True),
        "expired": ("v1", now - hour, False),
        "stale_consent": ("old", None, False),
    }
    try:
        for name, (consent, expires, expected) in cases.items():
            if expires and expires < now:
                continue
            doc, workspace = personal(engine, consent, expires)
            got = search_passages(
                engine, settings, Query(unit(0)), "q", [doc], [curated, workspace]
            )
            assert bool(got) is expected, name
            assert not search_passages(
                engine, settings, Query(unit(0)), "q", [doc], [curated]
            )
        # An expiry in the past cannot be inserted, so age a row instead.
        doc, workspace = personal(engine, "v1", now + hour)
        with engine.begin() as connection:
            connection.execute(sa.text("ALTER TABLE documents DISABLE TRIGGER USER"))
            connection.execute(
                sa.text(
                    "UPDATE documents SET created_at = now() - interval '2 hours', "
                    "updated_at = now() - interval '2 hours', "
                    "expires_at = now() - interval '1 hour' WHERE id=:d"
                ),
                {"d": doc},
            )
            connection.execute(sa.text("ALTER TABLE documents ENABLE TRIGGER USER"))
        assert not search_passages(
            engine, settings, Query(unit(0)), "q", [doc], [curated, workspace]
        )
    finally:
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "DELETE FROM source_fragments WHERE workspace_id IN (SELECT id FROM workspaces WHERE kind='personal')"
                )
            )
            connection.execute(
                sa.text("DELETE FROM documents WHERE workspace_kind='personal'")
            )
            connection.execute(sa.text("DELETE FROM workspaces WHERE kind='personal'"))
            connection.execute(sa.text("DELETE FROM users"))


def test_provider_error_is_mapped(env):
    engine, _, settings, workspace = env

    class Down(Query):
        def embed_query(self, text):
            raise EmbeddingError("timeout")

    with pytest.raises(ApiError) as caught:
        search_passages(
            engine, settings, Down(unit(0)), "q", [uuid.uuid4()], [workspace]
        )
    assert caught.value.status_code == 503
