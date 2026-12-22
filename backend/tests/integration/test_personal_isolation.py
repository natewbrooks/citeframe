"""Two visitors on PostgreSQL: owner-derived scope, 404 on foreign IDs, no cache."""

import hashlib
import uuid

import pytest
import sqlalchemy as sa
from app.errors import ApiError
from app.generation import generate_answer, resolve_documents
from app.main import create_app
from app.models import AuthSession, Document, SourceFragment, Workspace
from app.retrieval import search_passages
from app.seed import curated_workspace_id, seed_curated
from app.settings import load_settings
from app.storage import LocalObjectStore
from fastapi.testclient import TestClient
from tests.fakes import FakeGenerationProvider
from tests.integration.test_retrieval import Query, unit
from tests.samples import write_fixtures

ORIGIN = "https://app.example"
SECRET = b"private text of visitor A"


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


@pytest.fixture
def env(database_url, migrated_database, tmp_path):
    write_fixtures(tmp_path / "fixtures")
    settings = load_settings(
        {
            "DATABASE_URL": database_url,
            "VISITOR_WORKSPACES_ENABLED": "true",
            "CURRENT_CONSENT_VERSION": "v1",
            "CONSENT_NOTICE": "notice",
            "SESSION_SECRET": "s",
            "CSRF_SECRET": "c",
            "ALLOWED_ORIGIN": ORIGIN,
            "PUBLIC_CURATED_ENABLED": "true",
        }
    )
    store = LocalObjectStore(tmp_path / "originals")
    seed_curated(migrated_database, store, settings, tmp_path / "fixtures")
    application = create_app(settings)
    application.state.store = store

    def visitor():
        client = TestClient(
            application, base_url="https://testserver", raise_server_exceptions=False
        )
        reply = client.post(
            "/api/v1/session",
            json={"consent_version": "v1"},
            headers={"origin": ORIGIN},
        )
        assert reply.status_code == 201
        digest = hashlib.sha256(
            client.cookies.get("__Host-citeframe_session").encode()
        ).hexdigest()
        with migrated_database.connect() as connection:
            workspace = connection.execute(
                sa.select(Workspace.id)
                .join(AuthSession, AuthSession.user_id == Workspace.owner_user_id)
                .where(AuthSession.token_hash == digest)
            ).scalar_one()
        return client, workspace

    return migrated_database, settings, store, visitor


def add_document(env, workspace, **overrides):
    engine, _, store, _ = env
    key = f"personal/{workspace}/{uuid.uuid4()}"
    store.put(key, SECRET)
    values = (
        dict(
            workspace_id=workspace,
            workspace_kind="personal",
            filename="mine.txt",
            media_type="text/plain",
            document_kind="text",
            sha256=hashlib.sha256(SECRET).hexdigest(),
            size_bytes=len(SECRET),
            storage_key=key,
            object_state="stored",
            status="ready",
            index_status="indexed",
            embedding_profile="fake/test/768",
            consented_at=sa.func.now(),
            consent_version="v1",
        )
        | overrides
    )
    with engine.begin() as connection:
        document = connection.execute(
            sa.insert(Document).values(**values).returning(Document.id)
        ).scalar_one()
        fragment = connection.execute(
            sa.insert(SourceFragment)
            .values(
                workspace_id=workspace,
                document_id=document,
                document_kind="text",
                ordinal=1,
                kind="text_block",
                locator="block:1",
                content=SECRET.decode(),
                text_sha256="b" * 64,
                embedding=unit(0),
            )
            .returning(SourceFragment.id)
        ).scalar_one()
    return document, fragment


def paths(document, fragment):
    base = f"/api/v1/personal/documents/{document}"
    return [
        base,
        base + "/fragments",
        base + "/download",
        f"/api/v1/personal/evidence/{fragment}",
    ]


def test_owner_reads_everything_without_caching(env):
    _, _, _, visitor = env
    client, workspace = visitor()
    document, fragment = add_document(env, workspace)
    detail, fragments, download, evidence = (
        client.get(p) for p in paths(document, fragment)
    )
    assert detail.json()["consent_current"] is True and detail.json()["id"] == str(
        document
    )
    assert fragments.json()["items"][0]["content"] == SECRET.decode()
    assert download.content == SECRET
    assert download.headers["content-disposition"].startswith("attachment")
    assert evidence.json()["document"]["id"] == str(document)
    for reply in (detail, fragments, download, evidence):
        assert reply.status_code == 200
        assert reply.headers["cache-control"] == "no-store"


def test_foreign_unknown_and_forged_scope_are_404_and_anonymous_is_401(env):
    _, _, _, visitor = env
    _, workspace = visitor()
    other, _ = visitor()
    anonymous = TestClient(other.app, base_url="https://testserver")
    document, fragment = add_document(env, workspace)
    for path in paths(document, fragment):
        assert other.get(path).status_code == 404
        assert (
            other.get(path, params={"workspace_id": str(workspace)}).status_code == 404
        )
        assert (
            other.get(path, headers={"x-workspace-id": str(workspace)}).status_code
            == 404
        )
        assert anonymous.get(path).status_code == 401
    random = uuid.uuid4()
    assert other.get(paths(random, random)[0]).status_code == 404


def test_expired_and_deleting_files_are_hidden(env, migrated_database):
    _, _, _, visitor = env
    client, workspace = visitor()
    expired, expired_fragment = add_document(env, workspace, filename="old.txt")
    with migrated_database.begin() as connection:
        connection.execute(
            sa.update(Document)
            .where(Document.id == expired)
            .values(
                created_at=sa.func.now() - sa.text("interval '2 hours'"),
                expires_at=sa.func.now() - sa.text("interval '1 hour'"),
            )
        )
    deleting, deleting_fragment = add_document(
        env,
        workspace,
        sha256="c" * 64,
        status="deleting",
        index_status="pending",
        embedding_profile=None,
    )
    for document, fragment, status in (
        (expired, expired_fragment, "expired"),
        (deleting, deleting_fragment, "deleting"),
    ):
        detail, *hidden = (client.get(p) for p in paths(document, fragment))
        assert detail.json() == {
            "id": str(document),
            "status": status,
            "can_delete": True,
        }
        assert [r.status_code for r in hidden] == [404, 404, 404]


def test_services_never_cross_workspaces(env):
    engine, settings, _, visitor = env
    _, owner_space = visitor()
    _, other_space = visitor()
    document, _ = add_document(env, owner_space)
    curated = curated_workspace_id(engine)
    with pytest.raises(ApiError) as error:
        resolve_documents(engine, settings, other_space, [document])
    assert error.value.status_code == 404
    mine = resolve_documents(engine, settings, owner_space, [])
    theirs = resolve_documents(engine, settings, other_space, [])
    assert document in mine and document not in theirs and len(mine) == len(theirs) + 1
    assert resolve_documents(engine, settings, owner_space, [document]) == [document]
    assert (
        search_passages(
            engine, settings, Query(unit(0)), "q", [document], [curated, other_space]
        )
        == []
    )
    assert search_passages(
        engine, settings, Query(unit(0)), "q", [document], [curated, owner_space]
    )
    generator = FakeGenerationProvider("{}")
    answer = generate_answer(
        engine,
        settings,
        Query(unit(0)),
        generator,
        "q",
        [document],
        [curated, other_space],
    )
    assert answer.insufficient and generator.inputs == []


def test_same_file_may_exist_in_two_workspaces(env):
    _, _, _, visitor = env
    _, first = visitor()
    _, second = visitor()
    add_document(env, first)
    add_document(env, second)


def test_paid_and_mutating_personal_routes_are_not_mounted(env):
    _, _, _, visitor = env
    client, workspace = visitor()
    document, _ = add_document(env, workspace)
    base = "/api/v1/personal"
    attempts = [
        ("post", f"{base}/documents"),
        ("get", f"{base}/documents"),
        ("post", f"{base}/documents/{document}/retry"),
        ("post", f"{base}/documents/{document}/index"),
        ("delete", f"{base}/documents/{document}"),
        ("get", f"{base}/chat/sessions"),
        ("post", f"{base}/chat/sessions"),
        ("post", f"{base}/chat/sessions/{document}/messages"),
        ("post", f"{base}/quota"),
    ]
    for method, path in attempts:
        assert getattr(client, method)(path).status_code in (404, 405)


def test_curated_routes_ignore_personal_files(env):
    _, _, _, visitor = env
    client, workspace = visitor()
    add_document(env, workspace, filename="mine.txt")
    listing = client.get("/api/v1/documents").json()
    assert listing["total"] > 0
    assert all(item["filename"] != "mine.txt" for item in listing["items"])
