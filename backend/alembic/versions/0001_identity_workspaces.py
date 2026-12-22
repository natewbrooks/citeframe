"""Create anonymous identity, workspace ownership and optional usage accounting."""

from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision = "0001_identity_workspaces"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector VERSION '1.0.0'")
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workspaces"),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_workspaces_owner",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("owner_user_id", name="uq_workspaces_owner"),
        sa.UniqueConstraint("id", "kind", name="uq_workspaces_id_kind"),
        sa.CheckConstraint("kind IN ('curated','personal')", name="ck_workspaces_kind"),
        sa.CheckConstraint(
            "(kind='curated' AND owner_user_id IS NULL) OR (kind='personal' AND owner_user_id IS NOT NULL)",
            name="ck_workspaces_owner_kind",
        ),
    )
    op.create_index(
        "one_curated_workspace",
        "workspaces",
        ["kind"],
        unique=True,
        postgresql_where=sa.text("kind='curated'"),
    )
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_auth_sessions"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_auth_sessions_user", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("token_hash", name="uq_auth_sessions_token_hash"),
        sa.CheckConstraint(
            "token_hash ~ '^[0-9a-f]{64}$'", name="ck_auth_sessions_token_hash"
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_auth_sessions_expiry"),
    )
    op.create_index("auth_sessions_user", "auth_sessions", ["user_id"])
    op.create_index("auth_sessions_expiry", "auth_sessions", ["expires_at"])
    op.create_table(
        "usage_counters",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("usage_day", sa.Date(), nullable=False),
        sa.Column(
            "upload_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("ai_jobs", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.PrimaryKeyConstraint("id", name="pk_usage_counters"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_usage_counters_user", ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "user_id",
            "usage_day",
            name="uq_usage_counters_user_day",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            "upload_attempts >= 0", name="ck_usage_counters_upload_attempts"
        ),
        sa.CheckConstraint("ai_jobs >= 0", name="ck_usage_counters_ai_jobs"),
    )
    op.create_index("usage_counters_day", "usage_counters", ["usage_day"])
    op.bulk_insert(
        sa.table(
            "workspaces", sa.column("id", sa.Uuid()), sa.column("kind", sa.Text())
        ),
        [{"id": uuid4(), "kind": "curated"}],
    )


def downgrade():
    op.drop_index("usage_counters_day", table_name="usage_counters")
    op.drop_table("usage_counters")
    op.drop_index("auth_sessions_expiry", table_name="auth_sessions")
    op.drop_index("auth_sessions_user", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_index("one_curated_workspace", table_name="workspaces")
    op.drop_table("workspaces")
    op.drop_table("users")
    op.execute("DROP EXTENSION vector")
