"""Import transaction: fragments and facts commit with `ready`, or nothing does."""

import io
import json

import pytest
import sqlalchemy as sa
from app.errors import ApiError
from app.ingestion import upload_curated_document
from app.models import (
    Asset,
    AssetNetwork,
    Document,
    Finding,
    PolicyRule,
    SourceFragment,
)
from app.persistence import import_document
from app.settings import load_settings
from app.storage import LocalObjectStore
from openpyxl import Workbook

SETTINGS = load_settings({})
FACT_TABLES = (Finding, AssetNetwork, PolicyRule, Asset, SourceFragment, Document)


@pytest.fixture
def workspace(migrated_database):
    with migrated_database.connect() as connection:
        return connection.execute(
            sa.text("SELECT id FROM workspaces WHERE kind='curated'")
        ).scalar_one()


@pytest.fixture(autouse=True)
def clean(migrated_database):
    def wipe():
        with migrated_database.begin() as connection:
            for table in FACT_TABLES:
                connection.execute(sa.delete(table))

    wipe()
    yield
    wipe()


@pytest.fixture
def store(tmp_path):
    return LocalObjectStore(tmp_path)


def inventory(*hosts):
    book = Workbook()
    sheet = book.active
    sheet.title = "Assets"
    sheet.append(["hostname", "environment", "owner", "os"])
    for host in hosts:
        sheet.append([host, "production", "Ops", "Linux"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def network(*hosts):
    items = "".join(
        f'<asset hostname="{h}" segment="dmz" externally_accessible="true"/>'
        for h in hosts
    )
    return f"<network>{items}</network>".encode()


def findings(*pairs):
    return json.dumps(
        [
            {
                "finding_code": code,
                "hostname": host,
                "title": "Title",
                "severity": "critical",
                "discovered_on": "2026-12-05",
                "status": "open",
            }
            for host, code in pairs
        ]
    ).encode()


POLICY = b"rules:\n  critical: 7\n  high: 14\n"


def load(engine, store, workspace, kind, data):
    result = upload_curated_document(
        engine, store, SETTINGS, workspace, kind, "f", io.BytesIO(data)
    )
    return import_document(engine, store, SETTINGS, result.document_id)


def count(engine, table):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(sa.func.count()).select_from(table)
        ).scalar()


def status_of(engine, document_id):
    with engine.connect() as connection:
        return connection.execute(
            sa.select(Document.status, Document.error_code).where(
                Document.id == document_id
            )
        ).one()


def rejected(engine, store, workspace, kind, data, status, code):
    before = count(engine, SourceFragment)
    with pytest.raises(ApiError) as error:
        load(engine, store, workspace, kind, data)
    assert (error.value.status_code, error.value.code) == (status, code)
    assert tuple(status_of(engine, error.value.details["document_id"])) == (
        "failed",
        code,
    )
    assert count(engine, SourceFragment) == before
    return error.value


def test_all_formats_correlate(migrated_database, workspace, store):
    engine = migrated_database
    for kind, data in (
        ("inventory_xlsx", inventory("WEB-01", "db-01")),
        ("network_xml", network("web-01", "DB-01")),
        ("policy_yaml", POLICY),
        ("findings_json", findings(("web-01", "f-001"), ("DB-01", "F-002"))),
        ("text", b"hello world notes"),
    ):
        assert load(engine, store, workspace, kind, data).status == "ready"
    assert [count(engine, t) for t in (Asset, AssetNetwork, PolicyRule, Finding)] == [
        2,
        2,
        2,
        2,
    ]
    with engine.connect() as connection:
        joined = connection.execute(
            sa.select(Asset.hostname, Finding.finding_code, SourceFragment.locator)
            .join(Finding, Finding.asset_id == Asset.id)
            .join(SourceFragment, SourceFragment.id == Finding.source_fragment_id)
            .order_by(Finding.finding_code)
        ).all()
        kinds = (
            connection.execute(
                sa.select(SourceFragment.kind).where(
                    SourceFragment.document_kind == "text"
                )
            )
            .scalars()
            .all()
        )
    assert [tuple(r) for r in joined] == [
        ("WEB-01", "F-001", "/0"),
        ("DB-01", "F-002", "/1"),
    ]
    assert kinds == ["text_block"]


def test_unmatched_host_writes_nothing(migrated_database, workspace, store):
    load(migrated_database, store, workspace, "inventory_xlsx", inventory("WEB-01"))
    rejected(
        migrated_database,
        store,
        workspace,
        "network_xml",
        network("WEB-01", "GHOST-01"),
        422,
        "unmatched_host",
    )
    assert count(migrated_database, AssetNetwork) == 0


def test_network_before_inventory_fails(migrated_database, workspace, store):
    rejected(
        migrated_database,
        store,
        workspace,
        "network_xml",
        network("WEB-01"),
        422,
        "unmatched_host",
    )


def test_overlap_across_files_is_rejected(migrated_database, workspace, store):
    engine = migrated_database
    load(engine, store, workspace, "inventory_xlsx", inventory("WEB-01", "API-01"))
    load(engine, store, workspace, "network_xml", network("WEB-01"))
    load(engine, store, workspace, "policy_yaml", POLICY)
    load(engine, store, workspace, "findings_json", findings(("WEB-01", "F-1")))
    rejected(
        engine,
        store,
        workspace,
        "inventory_xlsx",
        inventory("DB-01", "web-01"),
        409,
        "canonical_conflict",
    )
    rejected(
        engine,
        store,
        workspace,
        "network_xml",
        network("WEB-01", "API-01"),
        409,
        "canonical_conflict",
    )
    rejected(
        engine,
        store,
        workspace,
        "policy_yaml",
        b"rules:\n  critical: 7\n",
        409,
        "canonical_conflict",
    )
    rejected(
        engine,
        store,
        workspace,
        "findings_json",
        findings(("WEB-01", "F-2"), ("WEB-01", "f-1")),
        409,
        "canonical_conflict",
    )
    assert [count(engine, t) for t in (Asset, AssetNetwork, PolicyRule, Finding)] == [
        2,
        1,
        2,
        1,
    ]


def test_invalid_file_fails_without_rows(migrated_database, workspace, store):
    rejected(
        migrated_database,
        store,
        workspace,
        "findings_json",
        b'[{"x": 1}]',
        422,
        "invalid_record",
    )


def test_lost_original_marks_failed(migrated_database, workspace, store):
    result = upload_curated_document(
        migrated_database, store, SETTINGS, workspace, "text", "f", io.BytesIO(b"abc")
    )
    with migrated_database.connect() as connection:
        key = connection.execute(
            sa.select(Document.storage_key).where(Document.id == result.document_id)
        ).scalar_one()
    store.delete(key)
    with pytest.raises(ApiError) as error:
        import_document(migrated_database, store, SETTINGS, result.document_id)
    assert error.value.code == "object_missing"
    assert tuple(status_of(migrated_database, result.document_id)) == (
        "failed",
        "object_missing",
    )
