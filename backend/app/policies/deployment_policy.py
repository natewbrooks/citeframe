"""Deployment limits applied at admission. Parsers, storage and retrieval never see them.

Callers hold the workspace lock (`reserve_operation_permit`) and pass its transaction.
Limits are configuration only, never database constraints.
"""

import datetime
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import Connection, Engine
from sqlalchemy.dialects.postgresql import insert

from app.errors import ApiError
from app.models import Document, UsageCounter
from app.settings import Settings
from app.workflow import WorkflowConnection, workspace_operation

USAGE_COLUMNS = {"upload": "upload_attempts", "ai": "ai_jobs"}
USAGE_SETTINGS = {"upload": "daily_uploads", "ai": "daily_ai_jobs"}
PUBLIC_LIMITS = (
    "max_upload_bytes",
    "max_pdf_pages",
    "max_documents_per_user",
    "document_retention_hours",
    "daily_uploads_per_user",
    "daily_ai_jobs_per_user",
    "daily_uploads_global",
    "daily_ai_jobs_global",
    "max_chat_sessions",
    "max_turns_per_session",
    "session_ttl_hours",
    "cleanup_interval_minutes",
)


def effective_limits(settings: Settings) -> dict[str, int | None]:
    """Public limits for `/capabilities`. None means no cap."""
    return {name: getattr(settings, name) for name in PUBLIC_LIMITS}


def calculate_expiration(
    settings: Settings, now: datetime.datetime | None = None
) -> datetime.datetime | None:
    """Deadline for a new upload, or None when retention is disabled."""
    if settings.document_retention_hours is None:
        return None
    now = now or datetime.datetime.now(datetime.UTC)
    return now + datetime.timedelta(hours=settings.document_retention_hours)


@contextmanager
def reserve_operation_permit(
    engine: Engine, settings: Settings, workspace_id: UUID
) -> Iterator[WorkflowConnection]:
    """One of `MAX_CONCURRENT_OPERATIONS` permits, then the workspace lock.

    Raises `OperationBusy` without waiting.
    """
    with workspace_operation(
        engine, workspace_id, settings.max_concurrent_operations
    ) as operation:
        yield operation


def count_documents(connection: Connection, workspace_id: UUID) -> int:
    """Every retained row counts: reserved, failed, deleting and expired included."""
    return connection.execute(
        sa.select(sa.func.count())
        .select_from(Document)
        .where(Document.workspace_id == workspace_id)
    ).scalar_one()


def check_document_capacity(
    connection: Connection, settings: Settings, workspace_id: UUID
) -> None:
    """409 when the workspace is full. Call under the workspace lock, before any PUT."""
    limit = settings.max_documents_per_user
    if limit is None:
        return
    used = count_documents(connection, workspace_id)
    if used >= limit:
        raise ApiError(
            409,
            "document_limit",
            "Document limit reached. Delete a file to upload another.",
            {"limit": limit, "used": used},
        )


def admit_upload(
    connection: Connection,
    settings: Settings,
    user_id: UUID,
    workspace_id: UUID,
    sha256: str,
    today: datetime.date | None = None,
) -> UUID | None:
    """Charge the upload attempt, then return a duplicate's ID or enforce the cap.

    None means a new row may be reserved. The charge stays on a duplicate. A full
    workspace raises, which rolls the charge back with the caller's transaction.
    """
    reserve_usage(connection, settings, user_id, "upload", today)
    existing = connection.execute(
        sa.select(Document.id).where(
            Document.workspace_id == workspace_id, Document.sha256 == sha256
        )
    ).scalar_one_or_none()
    if existing is None:
        check_document_capacity(connection, settings, workspace_id)
    return existing


def _utc_day(today: datetime.date | None) -> datetime.date:
    return today or datetime.datetime.now(datetime.UTC).date()


def seconds_until_reset(now: datetime.datetime | None = None) -> int:
    now = now or datetime.datetime.now(datetime.UTC)
    midnight = datetime.datetime.combine(
        now.date() + datetime.timedelta(days=1), datetime.time(), datetime.UTC
    )
    return max(1, int((midnight - now).total_seconds()))


def _caps(
    settings: Settings, user_id: UUID, kind: str
) -> list[tuple[UUID | None, int]]:
    """Enabled caps in lock order: global row, then the visitor's row."""
    name = USAGE_SETTINGS[kind]
    pairs = ((None, f"{name}_global"), (user_id, f"{name}_per_user"))
    return [(o, c) for o, field in pairs if (c := getattr(settings, field)) is not None]


def _row(owner: UUID | None, day: datetime.date):
    return (
        UsageCounter.user_id.is_not_distinct_from(owner),
        UsageCounter.usage_day == day,
    )


def reserve_usage(
    connection: Connection,
    settings: Settings,
    user_id: UUID,
    kind: str,
    today: datetime.date | None = None,
) -> None:
    """Count one `upload` or `ai` attempt for the UTC day, or raise 429.

    Rows are locked global first, then user. A refused attempt rolls back with the
    caller's transaction and is not charged. Nothing is ever refunded. With no cap
    enabled for `kind`, no row is touched.
    """
    caps = _caps(settings, user_id, kind)
    day, column = _utc_day(today), getattr(UsageCounter, USAGE_COLUMNS[kind])
    for owner, cap in caps:
        connection.execute(
            insert(UsageCounter)
            .values(user_id=owner, usage_day=day)
            .on_conflict_do_nothing(constraint="uq_usage_counters_user_day")
        )
        used = connection.execute(
            sa.select(column).where(*_row(owner, day)).with_for_update()
        ).scalar_one()
        if used >= cap:
            raise ApiError(
                429,
                "daily_limit",
                "The daily limit has been reached. Try again after midnight UTC.",
                {"scope": "global" if owner is None else "user"},
                {"Retry-After": str(seconds_until_reset())},
            )
    for owner, _ in caps:
        connection.execute(
            sa.update(UsageCounter)
            .where(*_row(owner, day))
            .values({column.key: column + 1})
        )


def remaining_today(
    connection: Connection,
    settings: Settings,
    user_id: UUID,
    kind: str,
    today: datetime.date | None = None,
) -> int | None:
    """Fewest attempts left across enabled caps, or None when none is enabled."""
    day, column = _utc_day(today), getattr(UsageCounter, USAGE_COLUMNS[kind])
    left = []
    for owner, cap in _caps(settings, user_id, kind):
        used = connection.execute(
            sa.select(column).where(*_row(owner, day))
        ).scalar_one_or_none()
        left.append(max(0, cap - (used or 0)))
    return min(left) if left else None
