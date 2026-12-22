"""Canonical facts need scoped typed sources and block source deletion."""

from datetime import date
from uuid import uuid4

import psycopg
import pytest
from tests.integration.test_document_migration import (
    create_document,
    create_fragment,
    create_workspace,
    insert_row,
)

FACT_KINDS = {
    "assets": ("inventory_xlsx", "inventory_row"),
    "asset_network": ("network_xml", "network_row"),
    "findings": ("findings_json", "finding_row"),
    "policy_rules": ("policy_yaml", "policy_rule"),
}


def source(connection, table):
    """Create a curated fragment of the table's typed source kind."""
    file_kind = FACT_KINDS[table][0]
    document = create_document(connection, kind=file_kind)
    return document[1], create_fragment(connection, document, file_kind)


def create_asset(connection, hostname="HOST1", **overrides):
    workspace, fragment = source(connection, "assets")
    asset = uuid4()
    insert_row(
        connection,
        "assets",
        dict(
            id=asset,
            workspace_id=workspace,
            hostname=hostname,
            environment="production",
            owner="ops",
            os="linux",
            source_fragment_id=fragment,
        )
        | overrides,
    )
    return workspace, asset, fragment


def create_network(connection, workspace, asset, **overrides):
    _, fragment = source(connection, "asset_network")
    insert_row(
        connection,
        "asset_network",
        dict(
            asset_id=asset,
            workspace_id=workspace,
            segment="dmz",
            externally_accessible=True,
            source_fragment_id=fragment,
        )
        | overrides,
    )


def create_finding(connection, workspace, asset, code="CVE-1", **overrides):
    _, fragment = source(connection, "findings")
    insert_row(
        connection,
        "findings",
        dict(
            id=uuid4(),
            workspace_id=workspace,
            asset_id=asset,
            finding_code=code,
            title="Title",
            severity="high",
            discovered_on=date(2026, 1, 1),
            status="open",
            source_fragment_id=fragment,
        )
        | overrides,
    )


def create_policy(connection, workspace, severity="high", **overrides):
    _, fragment = source(connection, "policy_rules")
    insert_row(
        connection,
        "policy_rules",
        dict(
            workspace_id=workspace,
            severity=severity,
            remediation_days=30,
            source_fragment_id=fragment,
        )
        | overrides,
    )


def rejected(connection, error, call, *args, **kwargs):
    with pytest.raises(error), connection.transaction():
        call(connection, *args, **kwargs)


def test_valid_facts_and_missing_policy_join(database_connection):
    workspace, asset, _ = create_asset(database_connection)
    create_network(database_connection, workspace, asset)
    create_finding(database_connection, workspace, asset)
    create_policy(database_connection, workspace, "low")
    assert database_connection.execute(
        "SELECT f.finding_code, p.remediation_days FROM findings f "
        "LEFT JOIN policy_rules p USING (workspace_id, severity)"
    ).fetchall() == [("CVE-1", None)]


@pytest.mark.parametrize(
    "override",
    [
        {"hostname": "lower"},
        {"hostname": ""},
        {"environment": "prod"},
        {"owner": ""},
        {"os": ""},
        {"source_kind": "network_row"},
    ],
)
def test_invalid_asset_rejected(database_connection, override):
    rejected(
        database_connection, psycopg.errors.CheckViolation, create_asset, **override
    )


def test_wrong_source_kind_or_workspace_rejected(database_connection):
    _, fragment = source(database_connection, "findings")
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        create_asset,
        source_fragment_id=fragment,
    )
    other = create_workspace(database_connection)
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        create_asset,
        workspace_id=other,
    )


def test_duplicate_hostname_and_source_rejected(database_connection):
    workspace, _, fragment = create_asset(database_connection)
    rejected(
        database_connection,
        psycopg.errors.UniqueViolation,
        create_asset,
        source_fragment_id=fragment,
    )
    _, fragment = source(database_connection, "assets")
    with (
        pytest.raises(psycopg.errors.UniqueViolation),
        database_connection.transaction(),
    ):
        insert_row(
            database_connection,
            "assets",
            dict(
                id=uuid4(),
                workspace_id=workspace,
                hostname="HOST1",
                environment="test",
                owner="o",
                os="o",
                source_fragment_id=fragment,
            ),
        )


def test_network_requires_asset_and_is_unique(database_connection):
    workspace, asset, _ = create_asset(database_connection)
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        create_network,
        workspace,
        uuid4(),
    )
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        create_network,
        workspace,
        asset,
        segment="",
    )
    create_network(database_connection, workspace, asset)
    rejected(
        database_connection,
        psycopg.errors.UniqueViolation,
        create_network,
        workspace,
        asset,
    )


@pytest.mark.parametrize(
    "override",
    [
        {"finding_code": "bad code"},
        {"title": ""},
        {"severity": "urgent"},
        {"status": "closed"},
        {"discovered_on": date(1899, 12, 31)},
    ],
)
def test_invalid_finding_rejected(database_connection, override):
    workspace, asset, _ = create_asset(database_connection)
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        create_finding,
        workspace,
        asset,
        **override,
    )


def test_finding_requires_asset_and_unique_code(database_connection):
    workspace, asset, _ = create_asset(database_connection)
    rejected(
        database_connection,
        psycopg.errors.ForeignKeyViolation,
        create_finding,
        workspace,
        uuid4(),
    )
    create_finding(database_connection, workspace, asset)
    rejected(
        database_connection,
        psycopg.errors.UniqueViolation,
        create_finding,
        workspace,
        asset,
    )
    create_finding(database_connection, workspace, asset, "CVE-2")


@pytest.mark.parametrize(
    "override",
    [{"severity": "urgent"}, {"remediation_days": 0}, {"remediation_days": 3651}],
)
def test_invalid_policy_rejected(database_connection, override):
    workspace = create_asset(database_connection)[0]
    rejected(
        database_connection,
        psycopg.errors.CheckViolation,
        create_policy,
        workspace,
        **override,
    )


def test_duplicate_policy_rejected(database_connection):
    workspace = create_asset(database_connection)[0]
    create_policy(database_connection, workspace)
    rejected(
        database_connection,
        psycopg.errors.UniqueViolation,
        create_policy,
        workspace,
    )


def test_source_deletion_blocked(database_connection):
    workspace, asset, fragment = create_asset(database_connection)
    create_network(database_connection, workspace, asset)
    create_finding(database_connection, workspace, asset)
    create_policy(database_connection, workspace)
    for table in FACT_KINDS:
        fragment = database_connection.execute(
            f"SELECT source_fragment_id FROM {table}"
        ).fetchone()[0]
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with database_connection.transaction():
                database_connection.execute(
                    "DELETE FROM source_fragments WHERE id=%s", (fragment,)
                )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with database_connection.transaction():
            database_connection.execute("DELETE FROM assets WHERE id=%s", (asset,))
