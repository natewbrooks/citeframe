"""Read-only `/personal` routes. Scope always comes from the cookie, never the client."""

from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import Engine

from app.documents import dto, fragment_page, get_engine, get_store, send_original
from app.errors import ApiError
from app.models import Document, SourceFragment
from app.policies.deployment_policy import (
    count_documents,
    remaining_today,
    seconds_until_reset,
)
from app.queries import evidence_body
from app.sessions import Visitor, require_enabled, require_visitor
from app.storage import ObjectStore

router = APIRouter(prefix="/api/v1/personal", dependencies=[Depends(require_enabled)])
EXPIRED = sa.func.coalesce(Document.expires_at <= sa.func.now(), False)


def owned_document(engine: Engine, visitor: Visitor, document_id: UUID):
    """The visitor's own row with an `expired` flag, else 404 for any other ID."""
    with engine.connect() as connection:
        row = connection.execute(
            sa.select(Document, EXPIRED.label("expired")).where(
                Document.id == document_id,
                Document.workspace_id == visitor.workspace_id,
            )
        ).first()
    if not row:
        raise ApiError(404, "not_found", "Document not found")
    return row


def visible_document(engine: Engine, visitor: Visitor, document_id: UUID):
    """Owned and neither expired nor deleting, else 404."""
    doc = owned_document(engine, visitor, document_id)
    if doc.expired or doc.status == "deleting":
        raise ApiError(404, "not_found", "Document not found")
    return doc


@router.get("/quota")
def get_quota(
    request: Request,
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    settings = request.app.state.settings
    with engine.connect() as connection:
        used = count_documents(connection, visitor.workspace_id)
        uploads, ai_jobs = (
            remaining_today(connection, settings, visitor.user_id, kind)
            for kind in ("upload", "ai")
        )
    capped = uploads is not None or ai_jobs is not None
    return {
        "used": used,
        "limit": settings.max_documents_per_user,
        "daily_uploads_remaining": uploads,
        "daily_ai_jobs_remaining": ai_jobs,
        "resets_in_seconds": seconds_until_reset() if capped else None,
        "live_ai_enabled": settings.live_ai_enabled,
    }


@router.get("/documents/{document_id}")
def get_document(
    request: Request,
    document_id: UUID,
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    doc = owned_document(engine, visitor, document_id)
    if doc.expired or doc.status == "deleting":
        status = "deleting" if doc.status == "deleting" else "expired"
        return {"id": str(doc.id), "status": status, "can_delete": True}
    settings = request.app.state.settings
    return dto(doc, False) | {
        "expires_at": doc.expires_at.isoformat() if doc.expires_at else None,
        "index_status": doc.index_status,
        "consent_current": doc.consent_version == settings.current_consent_version,
        "can_delete": True,
    }


@router.get("/documents/{document_id}/fragments")
def get_fragments(
    request: Request,
    document_id: UUID,
    limit: int | None = None,
    offset: int = 0,
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    doc = visible_document(engine, visitor, document_id)
    return fragment_page(engine, request.app.state.settings, doc, limit, offset)


@router.get("/documents/{document_id}/download")
def download_document(
    request: Request,
    document_id: UUID,
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> Response:
    doc = visible_document(engine, visitor, document_id)
    return send_original(request, engine, store, doc)


@router.get("/evidence/{fragment_id}")
def get_evidence(
    fragment_id: UUID,
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    """An owned, ready, unexpired fragment, else 404."""
    query = (
        sa.select(SourceFragment, Document.filename)
        .join(Document, SourceFragment.document_id == Document.id)
        .where(
            SourceFragment.id == fragment_id,
            Document.workspace_id == visitor.workspace_id,
            Document.status == "ready",
            sa.not_(EXPIRED),
        )
    )
    with engine.connect() as connection:
        row = connection.execute(query).first()
    if not row:
        raise ApiError(404, "not_found", "Evidence not found")
    return evidence_body(row)
