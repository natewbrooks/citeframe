"""Chat routes: check order, visitor scope, budget and provider failure."""

import json
import re

import pytest
import sqlalchemy as sa
from app.generation import GenerationError
from app.main import create_app
from app.models import ChatSession, Document, Message, SourceFragment
from app.seed import curated_workspace_id
from app.settings import load_settings
from app.storage import LocalObjectStore
from fastapi.testclient import TestClient
from tests.fakes import FakeGenerationProvider
from tests.integration.test_chat import add_pdf
from tests.integration.test_personal_upload import BASE, ORIGIN, send
from tests.integration.test_retrieval import Query, unit
from tests.pdfs import make_pdf

AI = {"GEMINI_API_KEY": "k", "GENERATION_MODEL": "g", "EMBEDDING_MODEL": "e"}
BASE_URL = "/api/v1/personal/chat/sessions"


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


def cite_all(system, prompt):
    ids = re.findall(r"PASSAGE id=(\S+?) ", prompt)
    return json.dumps({"text": "Answer.", "source_ids": ids})


@pytest.fixture
def make(database_url, migrated_database, tmp_path):
    store = LocalObjectStore(tmp_path / "originals")
    settings = load_settings({"DATABASE_URL": database_url, **BASE, **AI})
    sample = add_pdf(
        migrated_database,
        store,
        settings,
        curated_workspace_id(migrated_database),
        "sample.pdf",
    )

    def build(reply=cite_all, **extra):
        settings = load_settings({"DATABASE_URL": database_url, **BASE, **AI, **extra})
        application = create_app(settings)
        application.state.store = store
        application.state.embedder = Query(unit(0))
        application.state.generator = FakeGenerationProvider(reply)
        client = TestClient(
            application, base_url="https://testserver", raise_server_exceptions=False
        )
        token = client.post(
            "/api/v1/session",
            json={"consent_version": "v1"},
            headers={"origin": ORIGIN},
        ).json()["csrf_token"]
        client.headers.update({"origin": ORIGIN, "x-csrf-token": token})
        return client, application.state.generator

    return build, sample


def upload(client, engine, name):
    """An indexed own PDF, returning its document ID and fragment ID."""
    body = send(client, name, make_pdf([f"{name} body " * 20])).json()
    with engine.begin() as connection:
        connection.execute(
            sa.update(SourceFragment)
            .where(SourceFragment.document_id == body["id"])
            .values(embedding=unit(0))
        )
        connection.execute(
            sa.update(Document)
            .where(Document.id == body["id"])
            .values(index_status="indexed", embedding_profile="fake/test/768")
        )
    return body["id"]


def say(client, session, text="What is in the files?", sequence=0, **extra):
    return client.post(
        f"{BASE_URL}/{session}/messages",
        json={
            "message": text,
            "consent_version": "v1",
            "expected_last_sequence": sequence,
            **extra,
        },
    )


def new_chat(client):
    return client.post(BASE_URL, json={}).json()["id"]


def test_samples_own_files_and_a_mix_all_answer_with_citations(make, migrated_database):
    build, sample = make
    client, generator = build()
    own = upload(client, migrated_database, "own.pdf")
    chat = new_chat(client)
    for sequence, files in enumerate(
        [[], [str(sample[0])], [own], [str(sample[0]), own]]
    ):
        reply = say(client, chat, sequence=sequence * 2, file_ids=files)
        assert reply.status_code == 200, reply.text
        assert reply.json()["message"]["citations"]
    assert len(generator.inputs) == 4
    page = client.get(f"{BASE_URL}/{chat}/messages").json()
    assert page["last_sequence"] == 8 and len(page["items"]) == 8


def test_check_order_and_visitor_scope_make_no_provider_call(make, migrated_database):
    build, sample = make
    client, generator = build()
    other, _ = build()
    foreign = upload(other, migrated_database, "theirs.pdf")
    chat = new_chat(client)
    assert say(client, chat, file_ids=[foreign]).status_code == 404
    assert say(client, chat, file_ids=["not-a-uuid"]).status_code == 422
    assert say(client, chat, text="  ").status_code == 422
    assert say(client, chat, text="x" * 16_001).status_code == 422
    assert say(client, chat, consent_version="v0").status_code == 409
    bad = client.post(
        f"{BASE_URL}/{chat}/messages",
        json={"message": "hi", "consent_version": "v1", "expected_last_sequence": 0},
        headers={"x-csrf-token": "wrong"},
    )
    assert bad.status_code == 403
    assert other.get(f"{BASE_URL}/{chat}/messages").status_code == 404
    assert other.delete(f"{BASE_URL}/{chat}").status_code in (404, 405)
    assert say(client, chat, sequence=4).status_code == 409
    assert generator.inputs == []


def test_expired_and_deleting_files_are_refused(make, migrated_database):
    build, _ = make
    client, generator = build()
    expired, deleting = (
        upload(client, migrated_database, n) for n in ("a.pdf", "b.pdf")
    )
    with migrated_database.begin() as connection:
        connection.execute(
            sa.update(Document)
            .where(Document.id == expired)
            .values(
                created_at=sa.func.now() - sa.text("interval '2 hours'"),
                expires_at=sa.func.now() - sa.text("interval '1 hour'"),
            )
        )
        connection.execute(
            sa.update(Document)
            .where(Document.id == deleting)
            .values(status="deleting", index_status="pending", embedding_profile=None)
        )
    chat = new_chat(client)
    for file_id in (expired, deleting):
        assert say(client, chat, file_ids=[file_id]).status_code == 404
    assert generator.inputs == []


def test_budget_stops_extra_calls_and_failure_keeps_state(make, migrated_database):
    build, _ = make

    def fail(system, prompt):
        raise GenerationError("unavailable")

    client, generator = build(fail, DAILY_AI_JOBS_PER_USER="2")
    upload(client, migrated_database, "own.pdf")
    chat = new_chat(client)
    assert say(client, chat).status_code == 503
    with migrated_database.connect() as connection:
        assert (
            connection.execute(
                sa.select(sa.func.count()).select_from(Message)
            ).scalar_one()
            == 0
        )
    generator.response = cite_all
    assert say(client, chat).status_code == 200
    assert say(client, chat, sequence=2).status_code == 429
    assert len(generator.inputs) == 2


def test_client_limit_and_deletion_clears_history(make, migrated_database):
    build, _ = make
    client, generator = build(PER_CLIENT_HOURLY_AI_JOBS="1")
    own = upload(client, migrated_database, "own.pdf")
    chat = new_chat(client)
    assert say(client, chat, file_ids=[own]).status_code == 200
    limited = say(client, chat, sequence=2)
    assert limited.status_code == 429 and "retry-after" in limited.headers
    assert len(generator.inputs) == 1
    assert client.delete(f"/api/v1/personal/documents/{own}").status_code == 204
    assert client.get(BASE_URL).json()["total"] == 0
    with migrated_database.connect() as connection:
        assert (
            connection.execute(
                sa.select(sa.func.count()).select_from(ChatSession)
            ).scalar_one()
            == 0
        )
