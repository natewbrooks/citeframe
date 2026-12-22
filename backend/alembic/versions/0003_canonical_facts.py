"""Add typed canonical facts sourced from curated fragments."""

import sqlalchemy as sa
from alembic import op

revision = "0003_canonical_facts"
down_revision = "0002_documents_fragments"
branch_labels = None
depends_on = None

SEVERITIES = "severity IN ('critical','high','medium','low')"


def source_columns(kind):
    return [
        sa.Column("source_fragment_id", sa.Uuid(), nullable=False),
        sa.Column(
            "source_kind",
            sa.Text(),
            server_default=kind,
            nullable=False,
        ),
    ]


def source_fk(table):
    return sa.ForeignKeyConstraint(
        ["workspace_id", "source_fragment_id", "source_kind"],
        [
            "source_fragments.workspace_id",
            "source_fragments.id",
            "source_fragments.kind",
        ],
        name=f"fk_{table}_source",
        ondelete="RESTRICT",
    )


def upgrade():
    op.create_table(
        "assets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("hostname", sa.Text(), nullable=False),
        sa.Column("environment", sa.Text(), nullable=False),
        sa.Column("owner", sa.Text(), nullable=False),
        sa.Column("os", sa.Text(), nullable=False),
        *source_columns("inventory_row"),
        sa.CheckConstraint(
            "hostname ~ '^[A-Z0-9][A-Z0-9.-]{0,252}$'", name="ck_assets_hostname"
        ),
        sa.CheckConstraint(
            "environment IN ('production','development','test','staging')",
            name="ck_assets_environment",
        ),
        sa.CheckConstraint("length(owner) BETWEEN 1 AND 200", name="ck_assets_owner"),
        sa.CheckConstraint("length(os) BETWEEN 1 AND 200", name="ck_assets_os"),
        sa.CheckConstraint("source_kind='inventory_row'", name="ck_assets_source_kind"),
        source_fk("assets"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assets")),
        sa.UniqueConstraint("source_fragment_id", name="uq_assets_source_fragment"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_assets_workspace_id"),
        sa.UniqueConstraint(
            "workspace_id", "hostname", name="uq_assets_workspace_hostname"
        ),
    )
    op.create_table(
        "asset_network",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("segment", sa.Text(), nullable=False),
        sa.Column("externally_accessible", sa.Boolean(), nullable=False),
        *source_columns("network_row"),
        sa.CheckConstraint(
            "length(segment) BETWEEN 1 AND 100", name="ck_asset_network_segment"
        ),
        sa.CheckConstraint(
            "source_kind='network_row'", name="ck_asset_network_source_kind"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "asset_id"],
            ["assets.workspace_id", "assets.id"],
            name="fk_asset_network_asset",
            ondelete="RESTRICT",
        ),
        source_fk("asset_network"),
        sa.PrimaryKeyConstraint("asset_id", name=op.f("pk_asset_network")),
        sa.UniqueConstraint(
            "source_fragment_id", name="uq_asset_network_source_fragment"
        ),
    )
    op.create_table(
        "findings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("finding_code", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("discovered_on", sa.Date(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        *source_columns("finding_row"),
        sa.CheckConstraint(
            "finding_code ~ '^[A-Z0-9][A-Z0-9.-]{0,99}$'", name="ck_findings_code"
        ),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 500", name="ck_findings_title"),
        sa.CheckConstraint(SEVERITIES, name="ck_findings_severity"),
        sa.CheckConstraint(
            "discovered_on BETWEEN DATE '1900-01-01' AND DATE '2100-12-31'",
            name="ck_findings_discovered_on",
        ),
        sa.CheckConstraint("status IN ('open','resolved')", name="ck_findings_status"),
        sa.CheckConstraint("source_kind='finding_row'", name="ck_findings_source_kind"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "asset_id"],
            ["assets.workspace_id", "assets.id"],
            name="fk_findings_asset",
            ondelete="RESTRICT",
        ),
        source_fk("findings"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_findings")),
        sa.UniqueConstraint("source_fragment_id", name="uq_findings_source_fragment"),
        sa.UniqueConstraint("asset_id", "finding_code", name="uq_findings_asset_code"),
    )
    op.create_table(
        "policy_rules",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("remediation_days", sa.Integer(), nullable=False),
        *source_columns("policy_rule"),
        sa.CheckConstraint(SEVERITIES, name="ck_policy_rules_severity"),
        sa.CheckConstraint(
            "remediation_days BETWEEN 1 AND 3650", name="ck_policy_rules_days"
        ),
        sa.CheckConstraint(
            "source_kind='policy_rule'", name="ck_policy_rules_source_kind"
        ),
        source_fk("policy_rules"),
        sa.PrimaryKeyConstraint(
            "workspace_id", "severity", name=op.f("pk_policy_rules")
        ),
        sa.UniqueConstraint(
            "source_fragment_id", name="uq_policy_rules_source_fragment"
        ),
    )


def downgrade():
    op.drop_table("policy_rules")
    op.drop_table("findings")
    op.drop_table("asset_network")
    op.drop_table("assets")
