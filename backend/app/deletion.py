"""Delete one personal file: hide and detach in one transaction, then remove the object."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import Engine

from app.errors import ApiError
from app.ingestion import _busy, _update
from app.models import ChatSession, Document, Message, MessageEvidence, SourceFragment
from app.settings import Settings
from app.storage import ObjectStore, StorageUnavailable
from app.workflow import OperationBusy, workspace_operation


def delete_document(
    engine: Engine,
    store: ObjectStore,
    settings: Settings,
    workspace_id: UUID,
    document_id: UUID,
) -> None:
    """Delete an owned file. Safe to repeat after a storage failure (503).

    The first transaction marks the row `deleting`, resets its index state and drops
    vectors and every chat that included the file (by submitted ID or citation).
    The row and fragments go only after the object is confirmed absent.
    """
    included = (
        sa.select(Message.session_id)
        .outerjoin(
            MessageEvidence,
            (MessageEvidence.message_id == Message.id)
            & MessageEvidence.fragment_id.in_(
                sa.select(SourceFragment.id).where(
                    SourceFragment.document_id == document_id
                )
            ),
        )
        .where(
            Message.workspace_id == workspace_id,
            sa.or_(
                Message.query_context["file_ids"].has_key(str(document_id)),
                MessageEvidence.message_id.is_not(None),
            ),
        )
    )
    try:
        with workspace_operation(
            engine, workspace_id, settings.max_concurrent_operations
        ) as operation:
            with operation.transaction() as connection:
                key = connection.execute(
                    sa.select(Document.storage_key).where(
                        Document.id == document_id,
                        Document.workspace_id == workspace_id,
                    )
                ).scalar_one_or_none()
                if key is None:
                    raise ApiError(404, "not_found", "Document not found")
                _update(
                    connection,
                    document_id,
                    status="deleting",
                    index_status="pending",
                    embedding_profile=None,
                )
                connection.execute(
                    sa.update(SourceFragment)
                    .where(SourceFragment.document_id == document_id)
                    .values(embedding=None)
                )
                connection.execute(
                    sa.delete(ChatSession).where(ChatSession.id.in_(included))
                )
            try:
                store.delete(key)
            except StorageUnavailable:
                raise ApiError(503, "unavailable", "Storage unavailable") from None
            with operation.transaction() as connection:
                connection.execute(
                    sa.delete(Document).where(Document.id == document_id)
                )
    except OperationBusy:
        raise _busy() from None
