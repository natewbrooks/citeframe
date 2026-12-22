"""Relational workspace and evidence integrity; request authorization is separate."""

from datetime import date, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.constants import VECTOR_DIMENSIONS


class Base(DeclarativeBase):
    metadata = sa.MetaData(naming_convention={"pk": "pk_%(table_name)s"})


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()")
    )


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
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
        sa.Index(
            "one_curated_workspace",
            "kind",
            unique=True,
            postgresql_where=sa.text("kind='curated'"),
        ),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    owner_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()")
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_auth_sessions_user", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("token_hash", name="uq_auth_sessions_token_hash"),
        sa.CheckConstraint(
            "token_hash ~ '^[0-9a-f]{64}$'", name="ck_auth_sessions_token_hash"
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_auth_sessions_expiry"),
        sa.Index("auth_sessions_user", "user_id"),
        sa.Index("auth_sessions_expiry", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(sa.Uuid)
    token_hash: Mapped[str] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()")
    )
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))


class UsageCounter(Base):
    __tablename__ = "usage_counters"
    __table_args__ = (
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
        sa.Index("usage_counters_day", "usage_day"),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    usage_day: Mapped[date] = mapped_column(sa.Date)
    upload_attempts: Mapped[int] = mapped_column(
        sa.Integer, server_default=sa.text("0")
    )
    ai_jobs: Mapped[int] = mapped_column(sa.Integer, server_default=sa.text("0"))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["workspace_id", "workspace_kind"],
            ["workspaces.id", "workspaces.kind"],
            name="fk_documents_workspace",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("storage_key", name="uq_documents_storage_key"),
        sa.UniqueConstraint(
            "workspace_id", "sha256", name="uq_documents_workspace_hash"
        ),
        sa.UniqueConstraint(
            "workspace_id", "id", "document_kind", name="uq_documents_workspace_id_kind"
        ),
        sa.CheckConstraint(
            "length(filename) BETWEEN 1 AND 255", name="ck_documents_filename"
        ),
        sa.CheckConstraint(
            "length(media_type) BETWEEN 1 AND 120", name="ck_documents_media_type"
        ),
        sa.CheckConstraint(
            "document_kind IN ('pdf','word','spreadsheet','text','inventory_xlsx','network_xml','findings_json','policy_yaml')",
            name="ck_documents_kind",
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_documents_sha256"),
        sa.CheckConstraint("size_bytes > 0", name="ck_documents_size"),
        sa.CheckConstraint(
            "length(storage_key) BETWEEN 1 AND 512", name="ck_documents_storage_key"
        ),
        sa.CheckConstraint(
            "storage_key LIKE workspace_kind || '/%'",
            name="ck_documents_storage_prefix",
        ),
        sa.CheckConstraint(
            "object_state IN ('uncertain','stored','missing')",
            name="ck_documents_object_state",
        ),
        sa.CheckConstraint(
            "status IN ('reserved','processing','ready','failed','deleting')",
            name="ck_documents_status",
        ),
        sa.CheckConstraint(
            "index_status IN ('not_applicable','pending','indexing','indexed','failed')",
            name="ck_documents_index_status",
        ),
        sa.CheckConstraint(
            "length(embedding_profile) BETWEEN 1 AND 200",
            name="ck_documents_embedding_profile",
        ),
        sa.CheckConstraint("length(error_code) <= 80", name="ck_documents_error_code"),
        sa.CheckConstraint(
            "length(error_detail) <= 500", name="ck_documents_error_detail"
        ),
        sa.CheckConstraint(
            "(workspace_kind='curated' AND expires_at IS NULL AND consented_at IS NULL AND consent_version IS NULL AND status<>'deleting') OR (workspace_kind='personal' AND document_kind IN ('pdf','word','spreadsheet','text') AND (expires_at IS NULL OR expires_at > created_at) AND consented_at IS NOT NULL AND consent_version IS NOT NULL AND length(consent_version) BETWEEN 1 AND 80)",
            name="ck_documents_workspace_policy",
        ),
        sa.CheckConstraint("updated_at >= created_at", name="ck_documents_timestamps"),
        sa.CheckConstraint(
            "status NOT IN ('processing','ready') OR object_state='stored'",
            name="ck_documents_stored",
        ),
        sa.CheckConstraint(
            "status<>'reserved' OR object_state='uncertain'",
            name="ck_documents_reserved",
        ),
        sa.CheckConstraint(
            "(document_kind IN ('pdf','word','spreadsheet','text') AND index_status<>'not_applicable') OR (document_kind NOT IN ('pdf','word','spreadsheet','text') AND index_status='not_applicable')",
            name="ck_documents_index_kind",
        ),
        sa.CheckConstraint(
            "index_status NOT IN ('indexing','indexed','failed') OR status='ready'",
            name="ck_documents_index_ready",
        ),
        sa.CheckConstraint(
            "(index_status='indexed') = (embedding_profile IS NOT NULL)",
            name="ck_documents_index_profile",
        ),
        sa.Index(
            "documents_expiry",
            "expires_at",
            postgresql_where=sa.text("expires_at IS NOT NULL"),
        ),
        sa.Index("documents_workspace_created", "workspace_id", "created_at", "id"),
        sa.Index("documents_recovery", "status", "index_status", "updated_at"),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    workspace_kind: Mapped[str] = mapped_column(sa.Text)
    filename: Mapped[str] = mapped_column(sa.Text)
    media_type: Mapped[str] = mapped_column(sa.Text)
    document_kind: Mapped[str] = mapped_column(sa.Text)
    sha256: Mapped[str] = mapped_column(sa.Text)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    storage_key: Mapped[str] = mapped_column(sa.Text)
    object_state: Mapped[str] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(sa.Text)
    index_status: Mapped[str] = mapped_column(sa.Text)
    embedding_profile: Mapped[str | None] = mapped_column(sa.Text)
    error_code: Mapped[str | None] = mapped_column(sa.Text)
    error_detail: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        server_default=sa.text("now()"),
        server_onupdate=sa.FetchedValue(),
    )
    expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    consented_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    consent_version: Mapped[str | None] = mapped_column(sa.Text)
    is_listed: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.false())


class SourceFragment(Base):
    __tablename__ = "source_fragments"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["workspace_id", "document_id", "document_kind"],
            ["documents.workspace_id", "documents.id", "documents.document_kind"],
            name="fk_fragments_document",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "document_id", "ordinal", name="uq_fragments_document_ordinal"
        ),
        sa.UniqueConstraint(
            "document_id", "locator", name="uq_fragments_document_locator"
        ),
        sa.UniqueConstraint("workspace_id", "id", name="uq_fragments_workspace_id"),
        sa.UniqueConstraint(
            "workspace_id", "id", "kind", name="uq_fragments_workspace_id_kind"
        ),
        sa.CheckConstraint("ordinal >= 1", name="ck_fragments_ordinal"),
        sa.CheckConstraint(
            "length(locator) BETWEEN 1 AND 250", name="ck_fragments_locator"
        ),
        sa.CheckConstraint(
            "length(content) BETWEEN 1 AND 16000", name="ck_fragments_content"
        ),
        sa.CheckConstraint(
            "text_sha256 ~ '^[0-9a-f]{64}$'", name="ck_fragments_sha256"
        ),
        sa.CheckConstraint(
            "(document_kind='pdf' AND kind='pdf_text') OR (document_kind='word' AND kind='word_text') OR (document_kind='spreadsheet' AND kind='sheet_rows') OR (document_kind='text' AND kind='text_block') OR (document_kind='inventory_xlsx' AND kind='inventory_row') OR (document_kind='network_xml' AND kind='network_row') OR (document_kind='findings_json' AND kind='finding_row') OR (document_kind='policy_yaml' AND kind='policy_rule')",
            name="ck_fragments_kind",
        ),
        sa.CheckConstraint(
            "embedding IS NULL OR kind IN ('pdf_text','word_text','sheet_rows','text_block')",
            name="ck_fragments_embedding_kind",
        ),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    document_id: Mapped[UUID] = mapped_column(sa.Uuid)
    document_kind: Mapped[str] = mapped_column(sa.Text)
    ordinal: Mapped[int] = mapped_column(sa.Integer)
    kind: Mapped[str] = mapped_column(sa.Text)
    locator: Mapped[str] = mapped_column(sa.Text)
    content: Mapped[str] = mapped_column(sa.Text)
    text_sha256: Mapped[str] = mapped_column(sa.Text)
    embedding: Mapped[list[float] | None] = mapped_column(VECTOR(VECTOR_DIMENSIONS))


def source_columns(table, kind):
    return (
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_fragment_id", "source_kind"],
            [
                "source_fragments.workspace_id",
                "source_fragments.id",
                "source_fragments.kind",
            ],
            name=f"fk_{table}_source",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("source_fragment_id", name=f"uq_{table}_source_fragment"),
        sa.CheckConstraint(f"source_kind='{kind}'", name=f"ck_{table}_source_kind"),
    )


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (
        *source_columns("assets", "inventory_row"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_assets_workspace_id"),
        sa.UniqueConstraint(
            "workspace_id", "hostname", name="uq_assets_workspace_hostname"
        ),
        sa.CheckConstraint(
            "hostname ~ '^[A-Z0-9][A-Z0-9.-]{0,252}$'", name="ck_assets_hostname"
        ),
        sa.CheckConstraint(
            "environment IN ('production','development','test','staging')",
            name="ck_assets_environment",
        ),
        sa.CheckConstraint("length(owner) BETWEEN 1 AND 200", name="ck_assets_owner"),
        sa.CheckConstraint("length(os) BETWEEN 1 AND 200", name="ck_assets_os"),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    hostname: Mapped[str] = mapped_column(sa.Text)
    environment: Mapped[str] = mapped_column(sa.Text)
    owner: Mapped[str] = mapped_column(sa.Text)
    os: Mapped[str] = mapped_column(sa.Text)
    source_fragment_id: Mapped[UUID] = mapped_column(sa.Uuid)
    source_kind: Mapped[str] = mapped_column(
        sa.Text, server_default=sa.text("'inventory_row'")
    )


class AssetNetwork(Base):
    __tablename__ = "asset_network"
    __table_args__ = (
        *source_columns("asset_network", "network_row"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "asset_id"],
            ["assets.workspace_id", "assets.id"],
            name="fk_asset_network_asset",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "length(segment) BETWEEN 1 AND 100", name="ck_asset_network_segment"
        ),
    )
    asset_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    segment: Mapped[str] = mapped_column(sa.Text)
    externally_accessible: Mapped[bool] = mapped_column(sa.Boolean)
    source_fragment_id: Mapped[UUID] = mapped_column(sa.Uuid)
    source_kind: Mapped[str] = mapped_column(
        sa.Text, server_default=sa.text("'network_row'")
    )


class Finding(Base):
    __tablename__ = "findings"
    __table_args__ = (
        *source_columns("findings", "finding_row"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "asset_id"],
            ["assets.workspace_id", "assets.id"],
            name="fk_findings_asset",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("asset_id", "finding_code", name="uq_findings_asset_code"),
        sa.CheckConstraint(
            "finding_code ~ '^[A-Z0-9][A-Z0-9.-]{0,99}$'", name="ck_findings_code"
        ),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 500", name="ck_findings_title"),
        sa.CheckConstraint(
            "severity IN ('critical','high','medium','low')",
            name="ck_findings_severity",
        ),
        sa.CheckConstraint(
            "discovered_on BETWEEN DATE '1900-01-01' AND DATE '2100-12-31'",
            name="ck_findings_discovered_on",
        ),
        sa.CheckConstraint("status IN ('open','resolved')", name="ck_findings_status"),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    asset_id: Mapped[UUID] = mapped_column(sa.Uuid)
    finding_code: Mapped[str] = mapped_column(sa.Text)
    title: Mapped[str] = mapped_column(sa.Text)
    severity: Mapped[str] = mapped_column(sa.Text)
    discovered_on: Mapped[date] = mapped_column(sa.Date)
    status: Mapped[str] = mapped_column(sa.Text)
    source_fragment_id: Mapped[UUID] = mapped_column(sa.Uuid)
    source_kind: Mapped[str] = mapped_column(
        sa.Text, server_default=sa.text("'finding_row'")
    )


class PolicyRule(Base):
    __tablename__ = "policy_rules"
    __table_args__ = (
        *source_columns("policy_rules", "policy_rule"),
        sa.CheckConstraint(
            "severity IN ('critical','high','medium','low')",
            name="ck_policy_rules_severity",
        ),
        sa.CheckConstraint(
            "remediation_days BETWEEN 1 AND 3650", name="ck_policy_rules_days"
        ),
    )
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    severity: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    remediation_days: Mapped[int] = mapped_column(sa.Integer)
    source_fragment_id: Mapped[UUID] = mapped_column(sa.Uuid)
    source_kind: Mapped[str] = mapped_column(
        sa.Text, server_default=sa.text("'policy_rule'")
    )


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["workspace_id", "workspace_kind"],
            ["workspaces.id", "workspaces.kind"],
            name="fk_chat_sessions_workspace",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("workspace_id", "id", name="uq_chat_sessions_workspace_id"),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 200", name="ck_chat_title"),
        sa.CheckConstraint("workspace_kind='personal'", name="ck_chat_personal"),
        sa.Index("chat_sessions_scope_created", "workspace_id", "created_at", "id"),
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    workspace_kind: Mapped[str] = mapped_column(sa.Text)
    title: Mapped[str] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()")
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["workspace_id", "session_id"],
            ["chat_sessions.workspace_id", "chat_sessions.id"],
            name="fk_messages_session",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "session_id", "sequence", name="uq_messages_session_sequence"
        ),
        sa.UniqueConstraint(
            "workspace_id", "id", "role", name="uq_messages_workspace_id_role"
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
    )
    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    session_id: Mapped[UUID] = mapped_column(sa.Uuid)
    sequence: Mapped[int] = mapped_column(sa.Integer)
    role: Mapped[str] = mapped_column(sa.Text)
    content: Mapped[str] = mapped_column(sa.Text)
    query_context: Mapped[dict] = mapped_column(
        JSONB, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()")
    )


class MessageEvidence(Base):
    __tablename__ = "message_evidence"
    __table_args__ = (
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
        sa.UniqueConstraint(
            "message_id", "citation_order", name="uq_message_evidence_order"
        ),
        sa.CheckConstraint("message_role='assistant'", name="ck_message_evidence_role"),
        sa.CheckConstraint("citation_order >= 1", name="ck_message_evidence_order"),
        sa.CheckConstraint("length(reason) <= 500", name="ck_message_evidence_reason"),
        sa.CheckConstraint(
            "fragment_workspace_id=workspace_id OR fragment_workspace_kind='curated'",
            name="ck_message_evidence_scope",
        ),
        sa.Index("evidence_fragment", "fragment_id"),
        sa.Index("evidence_fragment_workspace", "fragment_workspace_id"),
    )
    message_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    fragment_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    fragment_workspace_id: Mapped[UUID] = mapped_column(sa.Uuid)
    fragment_workspace_kind: Mapped[str] = mapped_column(sa.Text)
    message_role: Mapped[str] = mapped_column(
        sa.Text, server_default=sa.text("'assistant'")
    )
    citation_order: Mapped[int] = mapped_column(sa.Integer)
    reason: Mapped[str | None] = mapped_column(sa.Text)
