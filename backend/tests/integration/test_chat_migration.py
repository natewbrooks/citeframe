"""Chats stay personal, ordered, and cite only own or curated evidence."""

from uuid import uuid4

import psycopg
import pytest
from tests.integration.test_document_migration import (
    create_document,
    create_fragment,
    create_workspace,
    insert_row,
)


def create_session(connection, workspace=None, **overrides):
    workspace = workspace or create_workspace(connection)
    session = uuid4()
    insert_row(
        connection,
        "chat_sessions",
        dict(
            id=session,
            workspace_id=workspace,
            workspace_kind="personal",
            title="Chat",
        )
        | overrides,
    )
    return workspace, session


def create_message(connection, workspace, session, sequence=1, **overrides):
    message = uuid4()
    insert_row(
        connection,
        "messages",
        dict(
            id=message,
            workspace_id=workspace,
            session_id=session,
            sequence=sequence,
            role="user" if sequence % 2 else "assistant",
            content="Question",
        )
        | overrides,
    )
    return message


def own_fragment(connection, workspace):
    document = create_document(connection, workspace)
    return create_fragment(connection, document), workspace


def sample_fragment(connection):
    document = create_document(connection)
    return create_fragment(connection, document), document[1]


def cite(connection, workspace, message, fragment, fragment_workspace, **overrides):
    kind = connection.execute(
        "SELECT kind FROM workspaces WHERE id=%s", (fragment_workspace,)
    ).fetchone()[0]
    insert_row(
        connection,
        "message_evidence",
        dict(
            message_id=message,
            fragment_id=fragment,
            workspace_id=workspace,
            fragment_workspace_id=fragment_workspace,
            fragment_workspace_kind=kind,
            citation_order=1,
        )
        | overrides,
    )


def rejected(connection, error, call, *args, **kwargs):
    with pytest.raises(error), connection.transaction():
        call(connection, *args, **kwargs)


def answered(connection):
    workspace, session = create_session(connection)
    create_message(connection, workspace, session)
    return workspace, session, create_message(connection, workspace, session, 2)


@pytest.mark.parametrize("override", [{"title": ""}, {"title": "x" * 201}])
def test_invalid_title_rejected(database_connection, override):
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        create_session,
        **override,
    )


def test_curated_chat_rejected(database_connection):
    curated = database_connection.execute(
        "SELECT id FROM workspaces WHERE kind='curated'"
    ).fetchone()[0]
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        create_session,
        curated,
        workspace_kind="curated",
    )


@pytest.mark.parametrize(
    "override",
    [
        {"sequence": 0},
        {"role": "user", "sequence": 2},
        {"role": "assistant", "sequence": 1},
        {"role": "system"},
        {"content": ""},
        {"query_context": "[]"},
    ],
)
def test_invalid_message_rejected(database_connection, override):
    workspace, session = create_session(database_connection)
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        create_message,
        workspace,
        session,
        **override,
    )


def test_message_sequence_and_workspace(database_connection):
    workspace, session = create_session(database_connection)
    create_message(database_connection, workspace, session)
    rejected(
        database_connection,
        psycopg.errors.UniqueViolation,
        create_message,
        workspace,
        session,
    )
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        create_message,
        create_workspace(database_connection),
        session,
        2,
    )


def test_sample_and_own_citations_accepted(database_connection):
    workspace, _, message = answered(database_connection)
    sample, sample_workspace = sample_fragment(database_connection)
    own, _ = own_fragment(database_connection, workspace)
    cite(database_connection, workspace, message, sample, sample_workspace)
    cite(database_connection, workspace, message, own, workspace, citation_order=2)


def test_other_visitor_fragment_rejected_even_when_forged(database_connection):
    workspace, _, message = answered(database_connection)
    other = create_workspace(database_connection)
    fragment, _ = own_fragment(database_connection, other)
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        cite,
        workspace,
        message,
        fragment,
        other,
    )
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        cite,
        workspace,
        message,
        fragment,
        other,
        fragment_workspace_kind="curated",
    )
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        cite,
        workspace,
        message,
        fragment,
        workspace,
    )


def test_invalid_citations_rejected(database_connection):
    workspace, session, assistant = answered(database_connection)
    user = database_connection.execute(
        "SELECT id FROM messages WHERE session_id=%s AND sequence=1", (session,)
    ).fetchone()[0]
    sample, sample_workspace = sample_fragment(database_connection)
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        cite,
        workspace,
        user,
        sample,
        sample_workspace,
    )
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        cite,
        workspace,
        assistant,
        sample,
        sample_workspace,
        message_role="user",
    )
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        cite,
        workspace,
        assistant,
        sample,
        sample_workspace,
        citation_order=0,
    )
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        cite,
        workspace,
        assistant,
        sample,
        sample_workspace,
        reason="x" * 501,
    )
    cite(database_connection, workspace, assistant, sample, sample_workspace)
    other, other_workspace = sample_fragment(database_connection)
    rejected(
        database_connection,
        psycopg.errors.UniqueViolation,
        cite,
        workspace,
        assistant,
        other,
        other_workspace,
    )


def test_chat_cascade_and_fragment_restrict(database_connection):
    workspace, session, message = answered(database_connection)
    fragment, _ = own_fragment(database_connection, workspace)
    cite(database_connection, workspace, message, fragment, workspace)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with database_connection.transaction():
            database_connection.execute(
                "DELETE FROM source_fragments WHERE id=%s", (fragment,)
            )
    database_connection.execute("DELETE FROM chat_sessions WHERE id=%s", (session,))
    for table in ("messages", "message_evidence"):
        assert database_connection.execute(
            f"SELECT count(*) FROM {table} WHERE workspace_id=%s", (workspace,)
        ).fetchone() == (0,)
    database_connection.execute("DELETE FROM source_fragments WHERE id=%s", (fragment,))
