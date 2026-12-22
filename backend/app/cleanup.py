"""Scheduled cleanup. Access control never waits on it: reads already hide expired files."""

import asyncio
import datetime
import logging
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import Engine

from app.constants import CLEANUP_BATCH, COUNTER_RETENTION_DAYS
from app.deletion import delete_document
from app.documents import app_engine, app_store
from app.errors import ApiError
from app.indexing import recover_stale_indexing
from app.models import (
    AuthSession,
    ChatSession,
    Document,
    UsageCounter,
    User,
    Workspace,
)
from app.persistence import recover_stale
from app.settings import Settings
from app.storage import ObjectStore

logger = logging.getLogger("app")
DUE = sa.or_(Document.expires_at <= sa.func.now(), Document.status == "deleting")


def purge_due_documents(
    engine: Engine,
    store: ObjectStore,
    settings: Settings,
    workspace_id: UUID | None = None,
) -> int:
    """Delete expired or half-deleted personal files, for one workspace or all.

    A busy lock or storage failure skips the file until the next run. Rows with no
    stored expiry (self-hosted) are never selected. Curated rows are never touched.
    """
    query = (
        sa.select(Document.id, Document.workspace_id)
        .where(Document.workspace_kind == "personal", DUE)
        .order_by(Document.updated_at)
        .limit(CLEANUP_BATCH)
    )
    if workspace_id:
        query = query.where(Document.workspace_id == workspace_id)
    with engine.connect() as connection:
        due = connection.execute(query).all()
    purged = 0
    for document_id, owner in due:
        try:
            delete_document(engine, store, settings, owner, document_id)
            purged += 1
        except ApiError as error:
            logger.info("cleanup skipped document=%s: %s", document_id, error.code)
    return purged


def prune_visitors(engine: Engine) -> dict[str, int]:
    """Drop expired sessions, idle visitors (no live session, file or chat), old counters."""
    cutoff = datetime.datetime.now(datetime.UTC).date() - datetime.timedelta(
        days=COUNTER_RETENTION_DAYS
    )
    with engine.begin() as connection:
        sessions = connection.execute(
            sa.delete(AuthSession).where(AuthSession.expires_at <= sa.func.now())
        ).rowcount
        idle = (
            sa.select(Workspace.id, User.id.label("user_id"))
            .join(User, User.id == Workspace.owner_user_id)
            .where(
                ~sa.exists().where(AuthSession.user_id == User.id),
                ~sa.exists().where(Document.workspace_id == Workspace.id),
            )
        ).subquery()
        connection.execute(
            sa.delete(ChatSession).where(
                ChatSession.workspace_id.in_(sa.select(idle.c.id))
            )
        )
        connection.execute(
            sa.delete(Workspace).where(Workspace.id.in_(sa.select(idle.c.id)))
        )
        users = connection.execute(
            sa.delete(User).where(
                ~sa.exists().where(Workspace.owner_user_id == User.id),
                ~sa.exists().where(AuthSession.user_id == User.id),
            )
        ).rowcount
        counters = connection.execute(
            sa.delete(UsageCounter).where(UsageCounter.usage_day < cutoff)
        ).rowcount
    return {"sessions": sessions, "visitors": users, "counters": counters}


def run_cleanup(engine: Engine, store: ObjectStore, settings: Settings) -> None:
    """One pass: purge, recover interrupted work, prune. Logs counts only."""
    purged = purge_due_documents(engine, store, settings)
    recovered = recover_stale(engine, store, settings)
    recovered += recover_stale_indexing(engine, settings)
    pruned = prune_visitors(engine)
    logger.info("cleanup purged=%s recovered=%s %s", purged, recovered, pruned)


async def cleanup_loop(app) -> None:
    """Run at startup, then every `CLEANUP_INTERVAL_MINUTES`. A failed pass is logged."""
    settings = app.state.settings
    while True:
        try:
            await asyncio.to_thread(
                run_cleanup, app_engine(app), app_store(app), settings
            )
        except Exception:
            logger.exception("cleanup failed")
        await asyncio.sleep(settings.cleanup_interval_minutes * 60)
