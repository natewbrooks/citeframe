"""Index or re-index one ready file: embed every chunk or store nothing."""

import datetime
import logging
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Request
from sqlalchemy import Engine

from app.constants import GENERAL_KINDS
from app.documents import dto, find_document, get_engine, get_store
from app.embeddings import (
    EmbeddingError,
    EmbeddingProvider,
    build_embedding_provider,
    normalize_vector,
)
from app.errors import ApiError
from app.ingestion import _busy, _update, read_original
from app.models import Document, SourceFragment
from app.policies.deployment_policy import reserve_usage
from app.security import require_admin
from app.settings import Settings
from app.storage import ObjectStore
from app.workflow import OperationBusy, workspace_operation

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/v1")
FAILURE_STATUS = {"rate_limited": 429}


def embedding_api_error(error: EmbeddingError) -> ApiError:
    return ApiError(FAILURE_STATUS.get(error.code, 503), error.code, "Embedding failed")


def _clear(connection, document_id: UUID) -> None:
    connection.execute(
        sa.update(SourceFragment)
        .where(SourceFragment.document_id == document_id)
        .values(embedding=None)
    )


def _check_eligible(doc, settings: Settings) -> None:
    """Ready, stored, general kind and, if personal, unexpired with current consent."""
    if (
        doc.document_kind not in GENERAL_KINDS
        or doc.status != "ready"
        or doc.object_state != "stored"
    ):
        raise ApiError(409, "wrong_state", "Document cannot be indexed")
    if doc.workspace_kind == "personal" and (
        (doc.expires_at and doc.expires_at <= datetime.datetime.now(datetime.UTC))
        or doc.consent_version != settings.current_consent_version
    ):
        raise ApiError(409, "not_eligible", "Document is expired or needs new consent")


def index_document(
    engine: Engine,
    store: ObjectStore,
    settings: Settings,
    provider: EmbeddingProvider,
    document_id: UUID,
    user_id: UUID | None = None,
) -> None:
    """Embed all fragments under the workspace lock, then commit them in one write.

    A visitor's `user_id` charges one daily AI attempt before any provider call.
    The profile and old vectors are cleared before any provider call. Any failure
    leaves `failed` with no vectors and no profile. Raises `ApiError`.
    """
    with engine.connect() as connection:
        row = connection.execute(
            sa.select(Document.workspace_id).where(Document.id == document_id)
        ).first()
    if not row:
        raise ApiError(404, "not_found", "Document not found")
    try:
        with workspace_operation(
            engine, row.workspace_id, settings.max_concurrent_operations
        ) as operation:
            with operation.transaction() as connection:
                doc = connection.execute(
                    sa.select(Document).where(Document.id == document_id)
                ).first()
            if not doc:
                raise ApiError(404, "not_found", "Document not found")
            _check_eligible(doc, settings)
            read_original(operation, store, doc)
            with operation.transaction() as connection:
                if user_id:
                    reserve_usage(connection, settings, user_id, "ai")
                _update(
                    connection,
                    document_id,
                    index_status="indexing",
                    embedding_profile=None,
                    error_code=None,
                )
                _clear(connection, document_id)
                fragments = connection.execute(
                    sa.select(SourceFragment.id, SourceFragment.content)
                    .where(SourceFragment.document_id == document_id)
                    .order_by(SourceFragment.ordinal)
                ).all()
            try:
                vectors = [
                    normalize_vector(v)
                    for v in provider.embed_documents([f.content for f in fragments])
                ]
                if len(vectors) != len(fragments):
                    raise EmbeddingError("invalid_vector")
            except EmbeddingError as error:
                with operation.transaction() as connection:
                    _clear(connection, document_id)
                    _update(
                        connection,
                        document_id,
                        index_status="failed",
                        embedding_profile=None,
                        error_code=error.code,
                    )
                raise embedding_api_error(error) from None
            with operation.transaction() as connection:
                connection.execute(
                    sa.update(SourceFragment)
                    .where(SourceFragment.id == sa.bindparam("fragment_id"))
                    .values(embedding=sa.bindparam("vector")),
                    [
                        {"fragment_id": f.id, "vector": v}
                        for f, v in zip(fragments, vectors)
                    ],
                )
                _update(
                    connection,
                    document_id,
                    index_status="indexed",
                    embedding_profile=provider.profile,
                )
    except OperationBusy:
        raise _busy() from None


def recover_stale_indexing(engine: Engine, settings: Settings) -> int:
    """Fail `indexing` rows older than the operation deadline and clear vectors."""
    stale = sa.select(Document.id, Document.workspace_id).where(
        Document.index_status == "indexing",
        Document.updated_at
        < sa.func.now()
        - sa.func.make_interval(0, 0, 0, 0, 0, 0, settings.operation_timeout_seconds),
    )
    with engine.connect() as connection:
        candidates = connection.execute(stale).all()
    changed = 0
    for document_id, workspace_id in candidates:
        try:
            with workspace_operation(
                engine, workspace_id, settings.max_concurrent_operations
            ) as operation:
                with operation.transaction() as connection:
                    if not connection.execute(
                        stale.where(Document.id == document_id)
                    ).first():
                        continue
                    _clear(connection, document_id)
                    _update(
                        connection,
                        document_id,
                        index_status="failed",
                        embedding_profile=None,
                        error_code="interrupted",
                    )
                changed += 1
        except OperationBusy:
            logger.info("index recovery skipped document=%s: busy", document_id)
    return changed


def get_embedder(request: Request) -> EmbeddingProvider:
    state = request.app.state
    if not hasattr(state, "embedder"):
        state.embedder = build_embedding_provider(state.settings)
    if state.embedder is None:
        raise ApiError(503, "ai_unavailable", "Embedding model is not configured")
    return state.embedder


@router.post("/documents/{document_id}/index", dependencies=[Depends(require_admin)])
def index_route(
    request: Request,
    document_id: UUID,
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
    provider: EmbeddingProvider = Depends(get_embedder),
) -> dict:
    find_document(engine, document_id, True)
    index_document(engine, store, request.app.state.settings, provider, document_id)
    return dto(find_document(engine, document_id, True), True)
