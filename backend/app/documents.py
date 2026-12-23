"""Curated `/documents` routes. Public readers see ready documents only."""

from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from sqlalchemy import Engine

from app.database import create_database_engine
from app.errors import ApiError
from app.ingestion import read_original, upload_document
from app.models import Document, SourceFragment
from app.persistence import import_document, retry_document
from app.schemas import CuratedDocumentList, FragmentList
from app.security import require_admin
from app.seed import curated_workspace_id
from app.settings import Settings
from app.storage import ObjectStore, attachment_headers, build_object_store
from app.workflow import OperationBusy, workspace_operation

router = APIRouter(prefix="/api/v1")


def app_engine(app) -> Engine:
    if not hasattr(app.state, "engine"):
        app.state.engine = create_database_engine(app.state.settings)
    return app.state.engine


def app_store(app) -> ObjectStore:
    if not hasattr(app.state, "store"):
        app.state.store = build_object_store(app.state.settings)
    return app.state.store


def get_engine(request: Request) -> Engine:
    return app_engine(request.app)


def get_store(request: Request) -> ObjectStore:
    return app_store(request.app)


async def curated_reader(request: Request) -> bool:
    """True for an admin. Others need `PUBLIC_CURATED_ENABLED`, else 401 or 403."""
    if request.headers.get("authorization") or not (
        request.app.state.settings.public_curated_enabled
    ):
        await require_admin(request)
        return True
    return False


def page_bounds(settings: Settings, limit: int | None, offset: int) -> tuple[int, int]:
    limit = settings.pagination_default_count if limit is None else limit
    if not 1 <= limit <= settings.pagination_max_count or offset < 0:
        raise ApiError(422, "invalid_request", "Invalid pagination")
    return limit, offset


def dto(doc, admin: bool) -> dict:
    out = {
        "id": str(doc.id),
        "filename": doc.filename,
        "document_kind": doc.document_kind,
        "media_type": doc.media_type,
        "size_bytes": doc.size_bytes,
        "status": doc.status,
        "created_at": doc.created_at.isoformat(),
        "is_listed": doc.is_listed,
    }
    if admin:
        out |= {
            "object_state": doc.object_state,
            "index_status": doc.index_status,
            "error_code": doc.error_code,
            "error_detail": doc.error_detail,
            "can_retry": doc.status in ("reserved", "failed")
            and doc.object_state != "missing",
        }
    return out


def find_document(engine: Engine, document_id: UUID, admin: bool):
    """Curated row visible to this reader, else 404."""
    query = sa.select(Document).where(
        Document.id == document_id, Document.workspace_kind == "curated"
    )
    if not admin:
        query = query.where(Document.status == "ready")
    with engine.connect() as connection:
        doc = connection.execute(query).first()
    if not doc:
        raise ApiError(404, "not_found", "Document not found")
    return doc


def fragment_page(
    engine: Engine, settings: Settings, doc, limit: int | None, offset: int
) -> dict:
    """One page of a ready document's fragments, 409 until it is ready."""
    limit, offset = page_bounds(settings, limit, offset)
    if doc.status != "ready":
        raise ApiError(409, "not_ready", "Document has no fragments yet")
    where = SourceFragment.document_id == doc.id
    with engine.connect() as connection:
        total = connection.execute(
            sa.select(sa.func.count()).select_from(SourceFragment).where(where)
        ).scalar_one()
        rows = connection.execute(
            sa.select(SourceFragment)
            .where(where)
            .order_by(SourceFragment.ordinal)
            .limit(limit)
            .offset(offset)
        ).all()
    items = [
        {
            "id": str(r.id),
            "ordinal": r.ordinal,
            "kind": r.kind,
            "locator": r.locator,
            "content": r.content,
        }
        for r in rows
    ]
    return {"items": items, "total": total}


def send_original(
    request: Request, engine: Engine, store: ObjectStore, doc
) -> Response:
    """Verified bytes only. A confirmed loss marks the document failed (409)."""
    if doc.object_state != "stored":
        raise ApiError(409, "wrong_state", "Original is not confirmed stored")
    try:
        with workspace_operation(
            engine,
            doc.workspace_id,
            request.app.state.settings.max_concurrent_operations,
        ) as operation:
            data = read_original(operation, store, doc)
    except OperationBusy:
        raise ApiError(409, "operation_busy", "Another operation is running") from None
    return Response(data, headers=attachment_headers(doc.filename))


@router.get(
    "/documents",
    response_model=CuratedDocumentList,
    response_model_exclude_unset=True,
)
def list_documents(
    request: Request,
    status: str | None = None,
    kind: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    admin: bool = Depends(curated_reader),
    engine: Engine = Depends(get_engine),
) -> dict:
    limit, offset = page_bounds(request.app.state.settings, limit, offset)
    where = [Document.workspace_kind == "curated"]
    if not admin:
        where.append(Document.status == "ready")
    if status:
        where.append(Document.status == status)
    if kind:
        where.append(Document.document_kind == kind)
    with engine.connect() as connection:
        total = connection.execute(
            sa.select(sa.func.count()).select_from(Document).where(*where)
        ).scalar_one()
        rows = connection.execute(
            sa.select(Document)
            .where(*where)
            .order_by(Document.created_at, Document.id)
            .limit(limit)
            .offset(offset)
        ).all()
    return {"items": [dto(row, admin) for row in rows], "total": total}


@router.get("/documents/{document_id}")
def get_document(
    document_id: UUID,
    admin: bool = Depends(curated_reader),
    engine: Engine = Depends(get_engine),
) -> dict:
    return dto(find_document(engine, document_id, admin), admin)


@router.get("/documents/{document_id}/fragments", response_model=FragmentList)
def get_fragments(
    request: Request,
    document_id: UUID,
    limit: int | None = None,
    offset: int = 0,
    admin: bool = Depends(curated_reader),
    engine: Engine = Depends(get_engine),
) -> dict:
    doc = find_document(engine, document_id, admin)
    return fragment_page(engine, request.app.state.settings, doc, limit, offset)


@router.get("/documents/{document_id}/download", dependencies=[Depends(require_admin)])
def download_document(
    request: Request,
    document_id: UUID,
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> Response:
    return send_original(
        request, engine, store, find_document(engine, document_id, True)
    )


@router.post("/documents", dependencies=[Depends(require_admin)])
def create_document(
    request: Request,
    response: Response,
    kind: str = Form(),
    file: UploadFile = File(),
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> dict:
    settings = request.app.state.settings
    result = upload_document(
        engine,
        store,
        settings,
        curated_workspace_id(engine),
        kind,
        file.filename or "",
        file.file,
    )
    if result.duplicate:
        response.status_code = 200
    else:
        result = import_document(engine, store, settings, result.document_id)
        response.status_code = 201
    return dto(find_document(engine, result.document_id, True), True)


@router.post("/documents/{document_id}/retry", dependencies=[Depends(require_admin)])
def retry(
    request: Request,
    document_id: UUID,
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
) -> dict:
    find_document(engine, document_id, True)
    retry_document(engine, store, request.app.state.settings, document_id)
    return dto(find_document(engine, document_id, True), True)
