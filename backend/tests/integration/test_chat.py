"""Persistent chats: ordered pairs, stale sequence, history inclusion and limits."""

import io
import json

import pytest
import sqlalchemy as sa
from app.chat import (
    create_session,
    delete_session,
    list_messages,
    list_sessions,
    send_message,
)
from app.errors import ApiError
from app.generation import GenerationError
from app.ingestion import upload_document
from app.models import Document, Message, SourceFragment, User, Workspace
from app.persistence import import_document
from app.seed import curated_workspace_id
from app.settings import load_settings
from app.storage import LocalObjectStore
from tests.fakes import FakeGenerationProvider
from tests.integration.test_retrieval import Query, unit
from tests.pdfs import make_pdf


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


def add_pdf(engine, store, settings, workspace_id, name, owner=None):
    data = make_pdf([f"{name} body text " * 10])
    result = upload_document(
        engine, store, settings, workspace_id, "pdf", name, io.BytesIO(data), owner
    )
    import_document(engine, store, settings, result.document_id)
    with engine.begin() as connection:
        connection.execute(
            sa.update(SourceFragment)
            .where(SourceFragment.document_id == result.document_id)
            .values(embedding=unit(0))
        )
        connection.execute(
            sa.update(Document)
            .where(Document.id == result.document_id)
            .values(index_status="indexed", embedding_profile="fake/test/768")
        )
        fragment = connection.execute(
            sa.select(SourceFragment.id).where(
                SourceFragment.document_id == result.document_id
            )
        ).scalar_one()
    return result.document_id, str(fragment)


@pytest.fixture
def env(database_url, migrated_database, tmp_path):
    settings = load_settings(
        {"DATABASE_URL": database_url, "CURRENT_CONSENT_VERSION": "v1"}
    )
    store = LocalObjectStore(tmp_path)
    with migrated_database.begin() as connection:
        user = connection.execute(sa.insert(User).returning(User.id)).scalar_one()
        workspace = connection.execute(
            sa.insert(Workspace)
            .values(owner_user_id=user, kind="personal")
            .returning(Workspace.id)
        ).scalar_one()
    sample = add_pdf(
        migrated_database,
        store,
        settings,
        curated_workspace_id(migrated_database),
        "sample.pdf",
    )
    own = add_pdf(
        migrated_database, store, settings, workspace, "own.pdf", (user, "v1")
    )
    return migrated_database, settings, workspace, sample, own


def owner(engine, workspace):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(Workspace.owner_user_id).where(Workspace.id == workspace)
        ).scalar_one()


def ask(env, session, text, expected, requested=(), reply=None, settings=None):
    engine, default, workspace, sample, own = env
    cited = [own[1]] if requested else [sample[1], own[1]]
    generator = FakeGenerationProvider(
        reply or json.dumps({"text": f"Answer to {text}", "source_ids": cited})
    )
    result = send_message(
        engine,
        settings or default,
        Query(unit(0)),
        generator,
        workspace,
        owner(engine, workspace),
        session,
        text,
        list(requested),
        expected,
    )
    return result, generator


def test_pair_cites_a_sample_and_an_own_file_and_survives_refresh(env):
    engine, settings, workspace, sample, own = env
    session = create_session(engine, settings, workspace, None)
    assert session["title"] == "New chat"
    sid = session["id"]
    result, _ = ask(env, sid, "first", 0)
    assert result["last_sequence"] == 2
    assert result["message"]["citations"] == [sample[1], own[1]]
    page = list_messages(engine, settings, workspace, sid, 0, None)
    assert [m["role"] for m in page["items"]] == ["user", "assistant"]
    assert page["last_sequence"] == 2
    assert page["items"][1]["citations"] == [sample[1], own[1]]
    assert (
        list_messages(engine, settings, workspace, sid, 1, 1)["items"][0]["sequence"]
        == 2
    )
    with engine.connect() as connection:
        context = connection.execute(
            sa.select(Message.query_context).where(Message.sequence == 1)
        ).scalar_one()
    assert set(context["file_ids"]) == {str(sample[0]), str(own[0])}
    assert context["intent"] == "question"
    assert list_sessions(engine, workspace)["items"][0]["title"] == "first"


def test_stale_sequence_makes_no_provider_call_and_failure_stores_nothing(env):
    engine, settings, workspace, *_ = env
    sid = create_session(engine, settings, workspace, "T")["id"]
    ask(env, sid, "first", 0)
    with pytest.raises(ApiError) as caught:
        _, generator = ask(env, sid, "again", 0)
    assert (caught.value.status_code, caught.value.code) == (409, "stale_sequence")

    def fail(system, prompt):
        raise GenerationError("unavailable")

    with pytest.raises(ApiError) as caught:
        ask(env, sid, "boom", 2, reply=fail)
    assert caught.value.status_code == 503
    assert (
        list_messages(engine, settings, workspace, sid, 0, None)["last_sequence"] == 2
    )


def test_turns_on_files_no_longer_included_are_not_sent(env):
    engine, settings, workspace, sample, own = env
    sid = create_session(engine, settings, workspace, None)["id"]
    ask(env, sid, "turn-one", 0)
    _, generator = ask(env, sid, "turn-two", 2, [own[0]])
    assert "turn-one" not in generator.inputs[0][1]
    _, generator = ask(env, sid, "turn-three", 4)
    prompt = generator.inputs[0][1]
    assert "turn-one" in prompt and "turn-two" in prompt


def test_limits_scope_and_delete(env):
    engine, settings, workspace, *_ = env
    tight = load_settings(
        {
            "DATABASE_URL": settings.database_url.get_secret_value(),
            "CURRENT_CONSENT_VERSION": "v1",
            "MAX_CHAT_SESSIONS": "1",
            "MAX_TURNS_PER_SESSION": "1",
        }
    )
    sid = create_session(engine, tight, workspace, None)["id"]
    with pytest.raises(ApiError) as caught:
        create_session(engine, tight, workspace, None)
    assert caught.value.code == "chat_limit"
    ask(env, sid, "one", 0, settings=tight)
    with pytest.raises(ApiError) as caught:
        ask(env, sid, "two", 2, settings=tight)
    assert caught.value.code == "turn_limit"
    assert list_sessions(engine, workspace)["total"] == 1
    delete_session(engine, workspace, sid)
    assert list_sessions(engine, workspace)["total"] == 0
    with pytest.raises(ApiError) as caught:
        delete_session(engine, workspace, sid)
    assert caught.value.status_code == 404
