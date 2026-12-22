"""Document integrity is independent of deployment admission limits."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

KINDS = {
    "pdf": "pdf_text",
    "word": "word_text",
    "spreadsheet": "sheet_rows",
    "text": "text_block",
    "inventory_xlsx": "inventory_row",
    "network_xml": "network_row",
    "findings_json": "finding_row",
    "policy_yaml": "policy_rule",
}


def create_workspace(connection):
    owner, workspace = uuid4(), uuid4()
    connection.execute("INSERT INTO users(id) VALUES (%s)", (owner,))
    connection.execute(
        "INSERT INTO workspaces(id,owner_user_id,kind) VALUES (%s,%s,'personal')",
        (workspace, owner),
    )
    return workspace


def insert_row(connection, table, values):
    connection.execute(
        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table),
            sql.SQL(",").join(map(sql.Identifier, values)),
            sql.SQL(",").join(sql.Placeholder() for _ in values),
        ),
        list(values.values()),
    )


def create_document(connection, workspace=None, kind="pdf", **overrides):
    personal = workspace is not None
    if workspace is None:
        workspace = connection.execute(
            "SELECT id FROM workspaces WHERE kind='curated'"
        ).fetchone()[0]
    identifier = uuid4()
    values = dict(
        id=identifier,
        workspace_id=workspace,
        workspace_kind="personal" if personal else "curated",
        filename="fixture",
        media_type="application/octet-stream",
        document_kind=kind,
        sha256=identifier.hex * 2,
        size_bytes=1,
        storage_key=f"{'personal' if personal else 'curated'}/{identifier}",
        object_state="stored",
        status="ready",
        index_status="pending" if kind in list(KINDS)[:4] else "not_applicable",
    )
    if personal:
        values.update(
            consented_at=connection.execute("SELECT now()").fetchone()[0],
            consent_version="test-v1",
        )
    values.update(overrides)
    insert_row(connection, "documents", values)
    return identifier, workspace


def create_fragment(connection, document, file_kind="pdf", **overrides):
    identifier = uuid4()
    values = dict(
        id=identifier,
        workspace_id=document[1],
        document_id=document[0],
        document_kind=file_kind,
        ordinal=1,
        kind=KINDS[file_kind],
        locator="lines:1-2",
        content="Synthetic evidence",
        text_sha256="a" * 64,
    )
    values.update(overrides)
    insert_row(connection, "source_fragments", values)
    return identifier


def test_three_personal_documents_without_expiry(database_connection):
    workspace = create_workspace(database_connection)
    for _ in range(3):
        create_document(database_connection, workspace)
    assert database_connection.execute(
        "SELECT count(*) FROM documents WHERE workspace_id=%s AND expires_at IS NULL",
        (workspace,),
    ).fetchone() == (3,)


@pytest.mark.parametrize("kind", KINDS)
def test_embedding_kind_contract(database_connection, kind):
    document = create_document(database_connection, kind=kind)
    vector = "[" + ",".join(["1"] * 768) + "]"
    if kind in list(KINDS)[:4]:
        create_fragment(database_connection, document, kind, embedding=vector)
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            with database_connection.transaction():
                create_fragment(database_connection, document, kind, embedding=vector)
        create_fragment(database_connection, document, kind)


@pytest.mark.parametrize(
    "override",
    [
        {"workspace_id": uuid4()},
        {"document_kind": "word"},
        {"kind": "inventory_row"},
        {"ordinal": 0},
        {"content": ""},
        {"text_sha256": "bad"},
        {"embedding": "[1,2,3]"},
    ],
)
def test_invalid_fragment_rejected(database_connection, override):
    document = create_document(database_connection)
    with (
        pytest.raises((psycopg.IntegrityError, psycopg.DataError)),
        database_connection.transaction(),
    ):
        create_fragment(database_connection, document, **override)


def test_scoped_document_and_fragment_references(database_connection):
    first, second = (
        create_workspace(database_connection),
        create_workspace(database_connection),
    )
    document = create_document(database_connection, first)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with database_connection.transaction():
            create_fragment(database_connection, document, workspace_id=second)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with database_connection.transaction():
            create_document(
                database_connection,
                first,
                workspace_kind="curated",
                storage_key="curated/forged",
                consented_at=None,
                consent_version=None,
            )


def test_fragment_uniqueness_and_cascade(database_connection):
    document = create_document(database_connection)
    create_fragment(database_connection, document)
    for override in ({"locator": "lines:3-4"}, {"ordinal": 2}):
        with pytest.raises(psycopg.errors.UniqueViolation):
            with database_connection.transaction():
                create_fragment(database_connection, document, **override)
    database_connection.execute("DELETE FROM documents WHERE id=%s", (document[0],))
    assert database_connection.execute(
        "SELECT count(*) FROM source_fragments WHERE document_id=%s", (document[0],)
    ).fetchone() == (0,)


@pytest.mark.parametrize("future_created", [False, True])
def test_updates_use_monotonic_database_clock(database_connection, future_created):
    stamp = database_connection.execute("SELECT now()+interval '1 minute'").fetchone()[
        0
    ]
    document = create_document(
        database_connection,
        **({"created_at": stamp, "updated_at": stamp} if future_created else {}),
    )
    old = database_connection.execute(
        "SELECT updated_at FROM documents WHERE id=%s", (document[0],)
    ).fetchone()[0]
    database_connection.execute(
        "UPDATE documents SET filename=%s,updated_at=%s WHERE id=%s",
        ("changed", datetime(2000, 1, 1, tzinfo=UTC), document[0]),
    )
    updated, db_now = database_connection.execute(
        "SELECT updated_at,now() FROM documents WHERE id=%s", (document[0],)
    ).fetchone()
    assert updated == max(old, db_now)


@pytest.mark.parametrize(
    "overrides",
    [
        {"sha256": "invalid"},
        {"size_bytes": 0},
        {"filename": ""},
        {"media_type": ""},
        {"object_state": "missing"},
        {"status": "reserved"},
        {"index_status": "indexed"},
        {"embedding_profile": "unearned"},
        {"index_status": "not_applicable"},
        {"status": "deleting", "index_status": "failed"},
        {"consented_at": None},
        {"consent_version": None},
        {"consent_version": ""},
        {"document_kind": "inventory_xlsx", "index_status": "not_applicable"},
        {"expires_at": datetime(2000, 1, 1, tzinfo=UTC)},
    ],
)
def test_invalid_personal_document_rejected(database_connection, overrides):
    workspace = create_workspace(database_connection)
    with pytest.raises(psycopg.IntegrityError), database_connection.transaction():
        create_document(database_connection, workspace, **overrides)


def test_deleting_indexed_document_requires_atomic_reset(database_connection):
    document = create_document(
        database_connection,
        create_workspace(database_connection),
        index_status="indexed",
        embedding_profile="test-profile",
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        with database_connection.transaction():
            database_connection.execute(
                "UPDATE documents SET status='deleting' WHERE id=%s", (document[0],)
            )
    database_connection.execute(
        "UPDATE documents SET status='deleting',index_status='pending',embedding_profile=NULL WHERE id=%s",
        (document[0],),
    )


def test_document_hash_deduplication_is_workspace_scoped(database_connection):
    first, second = (
        create_workspace(database_connection),
        create_workspace(database_connection),
    )
    create_document(database_connection, first, sha256="b" * 64)
    with pytest.raises(psycopg.errors.UniqueViolation):
        with database_connection.transaction():
            create_document(database_connection, first, sha256="b" * 64)
    create_document(database_connection, second, sha256="b" * 64)


@pytest.mark.parametrize(
    "overrides",
    [
        {"expires_at": datetime.now(UTC) + timedelta(days=1)},
        {"consented_at": datetime.now(UTC)},
        {"consent_version": "test-v1"},
        {"status": "deleting"},
    ],
)
def test_curated_documents_cannot_receive_visitor_lifecycle(
    database_connection, overrides
):
    with pytest.raises(psycopg.errors.CheckViolation):
        with database_connection.transaction():
            create_document(database_connection, **overrides)
