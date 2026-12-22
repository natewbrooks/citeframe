"""Relational identity and workspace integrity; request authorization is separate."""

from datetime import date, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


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
