"""Add personal chats, ordered turns and scoped citation evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_chat_provenance"
down_revision = "0003_canonical_facts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 200", name="ck_chat_title"),
        sa.CheckConstraint("workspace_kind='personal'", name="ck_chat_personal"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "workspace_kind"],
            ["workspaces.id", "workspaces.kind"],
            name="fk_chat_sessions_workspace",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_sessions")),
        sa.UniqueConstraint("workspace_id", "id", name="uq_chat_sessions_workspace_id"),
    )
    op.create_index(
        "chat_sessions_scope_created",
        "chat_sessions",
        ["workspace_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "query_context",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("sequence >= 1", name="ck_messages_sequence"),
        sa.CheckConstraint("role IN ('user','assistant')", name="ck_messages_role"),
        sa.CheckConstraint(
            "length(content) BETWEEN 1 AND 16000", name="ck_messages_content"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(query_context)='object'", name="ck_messages_query_context"
        ),
        sa.CheckConstraint(
            "(role='user' AND sequence%2=1) OR (role='assistant' AND sequence%2=0)",
            name="ck_messages_role_sequence",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "session_id"],
            ["chat_sessions.workspace_id", "chat_sessions.id"],
            name="fk_messages_session",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
        sa.UniqueConstraint(
            "session_id", "sequence", name="uq_messages_session_sequence"
        ),
        sa.UniqueConstraint(
            "workspace_id", "id", "role", name="uq_messages_workspace_id_role"
        ),
    )
    op.create_table(
        "message_evidence",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("fragment_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("fragment_workspace_id", sa.Uuid(), nullable=False),
        sa.Column("fragment_workspace_kind", sa.Text(), nullable=False),
        sa.Column(
            "message_role",
            sa.Text(),
            server_default=sa.text("'assistant'"),
            nullable=False,
        ),
        sa.Column("citation_order", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint("message_role='assistant'", name="ck_message_evidence_role"),
        sa.CheckConstraint("citation_order >= 1", name="ck_message_evidence_order"),
        sa.CheckConstraint("length(reason) <= 500", name="ck_message_evidence_reason"),
        sa.CheckConstraint(
            "fragment_workspace_id=workspace_id OR fragment_workspace_kind='curated'",
            name="ck_message_evidence_scope",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "message_id", "message_role"],
            ["messages.workspace_id", "messages.id", "messages.role"],
            name="fk_message_evidence_message",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fragment_workspace_id", "fragment_id"],
            ["source_fragments.workspace_id", "source_fragments.id"],
            name="fk_message_evidence_fragment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fragment_workspace_id", "fragment_workspace_kind"],
            ["workspaces.id", "workspaces.kind"],
            name="fk_message_evidence_workspace",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "message_id", "fragment_id", name=op.f("pk_message_evidence")
        ),
        sa.UniqueConstraint(
            "message_id", "citation_order", name="uq_message_evidence_order"
        ),
    )
    op.create_index(
        "evidence_fragment", "message_evidence", ["fragment_id"], unique=False
    )
    op.create_index(
        "evidence_fragment_workspace",
        "message_evidence",
        ["fragment_workspace_id"],
        unique=False,
    )


def downgrade():
    op.drop_table("message_evidence")
    op.drop_table("messages")
    op.drop_table("chat_sessions")
