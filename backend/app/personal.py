"""Read-only `/personal` routes. Scope always comes from the cookie, never the client."""

import os
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from sqlalchemy import Engine

from app.constants import PERSONAL_EXTENSIONS
from app.deletion import delete_document
from app.documents import dto, fragment_page, get_engine, get_store, send_original
from app.embeddings import EmbeddingProvider
from app.errors import ApiError
from app.indexing import get_embedder, index_document
from app.ingestion import upload_document
from app.models import Document, SourceFragment
from app.persistence import import_document, retry_document
from app.policies.deployment_policy import (
    count_documents,
    remaining_today,
    seconds_until_reset,
)
from app.queries import evidence_body
from app.schemas import FragmentList, OwnedDocument, OwnedDocumentList, Quota
from app.security import client_address
from app.sessions import Visitor, require_csrf, require_enabled, require_visitor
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


@router.get("/quota", response_model=Quota)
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


def owned_body(settings, doc) -> dict:
    """Owner view of a row. Expired or deleting files show only their state."""
    if doc.expired or doc.status == "deleting":
        status = "deleting" if doc.status == "deleting" else "expired"
        return {"id": str(doc.id), "status": status, "can_delete": True}
    return dto(doc, False) | {
        "expires_at": doc.expires_at.isoformat() if doc.expires_at else None,
        "index_status": doc.index_status,
        "consent_current": doc.consent_version == settings.current_consent_version,
        "can_delete": True,
    }


@router.get(
    "/documents", response_model=OwnedDocumentList, response_model_exclude_unset=True
)
def list_documents(
    request: Request,
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    with engine.connect() as connection:
        rows = connection.execute(
            sa.select(Document, EXPIRED.label("expired"))
            .where(Document.workspace_id == visitor.workspace_id)
            .order_by(Document.created_at, Document.id)
        ).all()
    settings = request.app.state.settings
    return {"items": [owned_body(settings, row) for row in rows], "total": len(rows)}


@router.post(
    "/documents", response_model=OwnedDocument, response_model_exclude_unset=True
)
def upload_document_route(
    request: Request,
    response: Response,
    file: UploadFile = File(),
    consent_version: str = Form(),
    visitor: Visitor = Depends(require_csrf),
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> dict:
    settings = request.app.state.settings
    if consent_version != settings.current_consent_version:
        raise ApiError(409, "consent_outdated", "Consent version is outdated")
    name = file.filename or ""
    kind = PERSONAL_EXTENSIONS.get(os.path.splitext(name)[1].lower())
    if kind is None:
        raise ApiError(422, "unsupported_type", "Unsupported file type")
    wait = request.app.state.upload_limiter.hit(client_address(request, settings))
    if wait is not None:
        raise ApiError(
            429, "rate_limited", "Too many requests", None, {"Retry-After": str(wait)}
        )
    result = upload_document(
        engine,
        store,
        settings,
        visitor.workspace_id,
        kind,
        name,
        file.file,
        (visitor.user_id, consent_version),
    )
    if result.duplicate:
        response.status_code = 200
    else:
        import_document(engine, store, settings, result.document_id)
        response.status_code = 201
    return owned_body(settings, owned_document(engine, visitor, result.document_id))


@router.post(
    "/documents/{document_id}/retry",
    response_model=OwnedDocument,
    response_model_exclude_unset=True,
)
def retry_document_route(
    request: Request,
    document_id: UUID,
    visitor: Visitor = Depends(require_csrf),
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> dict:
    settings = request.app.state.settings
    visible_document(engine, visitor, document_id)
    retry_document(engine, store, settings, document_id)
    return owned_body(settings, owned_document(engine, visitor, document_id))


@router.post(
    "/documents/{document_id}/index",
    response_model=OwnedDocument,
    response_model_exclude_unset=True,
)
def index_document_route(
    request: Request,
    document_id: UUID,
    visitor: Visitor = Depends(require_csrf),
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> dict:
    settings = request.app.state.settings
    visible_document(engine, visitor, document_id)
    if not settings.live_ai_enabled:
        raise ApiError(503, "ai_unavailable", "Live AI is not available")
    provider: EmbeddingProvider = get_embedder(request)
    index_document(engine, store, settings, provider, document_id, visitor.user_id)
    return owned_body(settings, owned_document(engine, visitor, document_id))


@router.delete("/documents/{document_id}", status_code=204)
def delete_document_route(
    request: Request,
    document_id: UUID,
    visitor: Visitor = Depends(require_csrf),
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> Response:
    owned_document(engine, visitor, document_id)
    delete_document(
        engine,
        store,
        request.app.state.settings,
        visitor.workspace_id,
        document_id,
    )
    return Response(status_code=204)


@router.get("/documents/{document_id}")
def get_document(
    request: Request,
    document_id: UUID,
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    return owned_body(
        request.app.state.settings, owned_document(engine, visitor, document_id)
    )


@router.get("/documents/{document_id}/fragments", response_model=FragmentList)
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
