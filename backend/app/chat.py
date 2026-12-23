"""Persistent personal chats: bounded history, ordered turns and cited evidence."""

import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, Engine

from app.constants import (
    CHARS_PER_TOKEN,
    CHAT_TITLE_CHARS,
    HISTORY_SHARE,
    MAX_MESSAGE_CHARS,
    MAX_REQUESTED_FILES,
    NEW_CHAT_TITLE,
)
from app.documents import get_engine
from app.embeddings import EmbeddingProvider
from app.errors import ApiError
from app.generation import (
    GenerationProvider,
    build_generation_provider,
    generate_answer,
    resolve_documents,
)
from app.indexing import get_embedder
from app.ingestion import _busy
from app.models import ChatSession, Document, Message, MessageEvidence, SourceFragment
from app.policies.deployment_policy import reserve_usage
from app.schemas import ChatMessageList, ChatSessionList, ChatTurn
from app.schemas import ChatSession as ChatSessionBody
from app.security import client_address
from app.seed import curated_workspace_id
from app.sessions import Visitor, require_csrf, require_enabled, require_visitor
from app.settings import Settings
from app.workflow import OperationBusy, workspace_operation


def _last_sequence(
    connection: Connection, workspace_id: UUID, session_id: UUID, lock: bool = False
) -> int:
    """The session's newest sequence (0 when empty), else 404. `lock` blocks rivals."""
    query = sa.select(ChatSession.id).where(
        ChatSession.workspace_id == workspace_id, ChatSession.id == session_id
    )
    if connection.execute(query.with_for_update() if lock else query).first() is None:
        raise ApiError(404, "not_found", "Chat not found")
    return connection.execute(
        sa.select(sa.func.coalesce(sa.func.max(Message.sequence), 0)).where(
            Message.session_id == session_id
        )
    ).scalar_one()


def _check_turn(settings: Settings, last: int, expected: int) -> None:
    if last != expected:
        raise ApiError(
            409, "stale_sequence", "The chat changed", {"last_sequence": last}
        )
    if settings.max_turns_per_session is not None and (
        last // 2 >= settings.max_turns_per_session
    ):
        raise ApiError(409, "turn_limit", "This chat has reached its turn limit")


def session_body(row) -> dict:
    return {
        "id": str(row.id),
        "title": row.title,
        "created_at": row.created_at.isoformat(),
    }


def create_session(
    engine: Engine, settings: Settings, workspace_id: UUID, title: str | None
) -> dict:
    """New empty chat, 409 at the chat limit. The workspace row lock orders racers."""
    with engine.begin() as connection:
        connection.execute(
            sa.text("SELECT 1 FROM workspaces WHERE id=:id FOR UPDATE"),
            {"id": workspace_id},
        )
        count = connection.execute(
            sa.select(sa.func.count()).where(ChatSession.workspace_id == workspace_id)
        ).scalar_one()
        if (
            settings.max_chat_sessions is not None
            and count >= settings.max_chat_sessions
        ):
            raise ApiError(409, "chat_limit", "Delete a chat to start another")
        return session_body(
            connection.execute(
                sa.insert(ChatSession)
                .values(
                    workspace_id=workspace_id,
                    workspace_kind="personal",
                    title=title or NEW_CHAT_TITLE,
                )
                .returning(ChatSession)
            ).one()
        )


def list_sessions(engine: Engine, workspace_id: UUID) -> dict:
    """Newest first."""
    with engine.connect() as connection:
        rows = connection.execute(
            sa.select(ChatSession)
            .where(ChatSession.workspace_id == workspace_id)
            .order_by(ChatSession.created_at.desc(), ChatSession.id.desc())
        ).all()
    return {"items": [session_body(r) for r in rows], "total": len(rows)}


def delete_session(engine: Engine, workspace_id: UUID, session_id: UUID) -> None:
    """Messages and evidence go with it (cascade)."""
    with engine.begin() as connection:
        deleted = connection.execute(
            sa.delete(ChatSession).where(
                ChatSession.workspace_id == workspace_id, ChatSession.id == session_id
            )
        ).rowcount
    if not deleted:
        raise ApiError(404, "not_found", "Chat not found")


def _message_body(row, citations: list[str]) -> dict:
    return {
        "id": str(row.id),
        "sequence": row.sequence,
        "role": row.role,
        "content": row.content,
        "created_at": row.created_at.isoformat(),
        "citations": citations,
        "facts": row.query_context.get("facts", []),
    }


def list_messages(
    engine: Engine,
    settings: Settings,
    workspace_id: UUID,
    session_id: UUID,
    after: int,
    limit: int | None,
) -> dict:
    """Messages after sequence `after`, oldest first. `last_sequence` covers the whole chat."""
    limit = min(
        limit or settings.pagination_default_count, settings.pagination_max_count
    )
    with engine.connect() as connection:
        last = _last_sequence(connection, workspace_id, session_id)
        rows = connection.execute(
            sa.select(Message)
            .where(Message.session_id == session_id, Message.sequence > after)
            .order_by(Message.sequence)
            .limit(limit)
        ).all()
        cited: dict[UUID, list[str]] = {}
        for evidence in connection.execute(
            sa.select(MessageEvidence.message_id, MessageEvidence.fragment_id)
            .where(MessageEvidence.message_id.in_([r.id for r in rows]))
            .order_by(MessageEvidence.citation_order)
        ):
            cited.setdefault(evidence.message_id, []).append(str(evidence.fragment_id))
    return {
        "items": [_message_body(r, cited.get(r.id, [])) for r in rows],
        "last_sequence": last,
    }


def _history(
    connection: Connection, settings: Settings, session_id: UUID, included: set[str]
) -> list[tuple[str, str]]:
    """Newest turns within the history budget whose files are all still included.

    A turn is a user and assistant pair, so a turn is sent or dropped as a unit.
    """
    rows = connection.execute(
        sa.select(
            Message.sequence, Message.role, Message.content, Message.query_context
        )
        .where(Message.session_id == session_id)
        .order_by(Message.sequence.desc())
    ).all()
    budget = settings.max_context_tokens * CHARS_PER_TOKEN // HISTORY_SHARE
    kept: list[tuple[str, str]] = []
    for assistant, user in zip(rows[0::2], rows[1::2]):
        text = len(user.content) + len(assistant.content)
        if not set(user.query_context.get("file_ids", [])) <= included:
            continue
        if text > budget:
            break
        budget -= text
        kept[:0] = [("User", user.content), ("Assistant", assistant.content)]
    return kept


def send_message(
    engine: Engine,
    settings: Settings,
    embedder: EmbeddingProvider,
    generator: GenerationProvider,
    workspace_id: UUID,
    user_id: UUID,
    session_id: UUID,
    message: str,
    requested: list[UUID],
    expected_last_sequence: int,
    intent: str | None = None,
) -> dict:
    """Permit and workspace lock, then one charged turn. 409 when another operation runs.

    The lock also keeps a file from being deleted or expired mid-turn.
    """
    try:
        with workspace_operation(
            engine, workspace_id, settings.max_concurrent_operations
        ):
            return _answer_turn(
                engine,
                settings,
                embedder,
                generator,
                workspace_id,
                user_id,
                session_id,
                message,
                requested,
                expected_last_sequence,
                intent,
            )
    except OperationBusy:
        raise _busy() from None


def _answer_turn(
    engine: Engine,
    settings: Settings,
    embedder: EmbeddingProvider,
    generator: GenerationProvider,
    workspace_id: UUID,
    user_id: UUID,
    session_id: UUID,
    message: str,
    requested: list[UUID],
    expected_last_sequence: int,
    intent: str | None = None,
) -> dict:
    """Answer one message and store the pair, or store nothing.

    The sequence is checked before the provider call and again, under a row lock,
    at commit. One daily AI attempt is charged after the first check and before the
    call, and is not refunded. No transaction is open during the provider call.
    """
    document_ids = resolve_documents(engine, settings, workspace_id, requested)
    with engine.begin() as connection:
        _check_turn(
            settings,
            _last_sequence(connection, workspace_id, session_id),
            expected_last_sequence,
        )
        history = _history(
            connection, settings, session_id, {str(i) for i in document_ids}
        )
        reserve_usage(connection, settings, user_id, "ai")
    answer = generate_answer(
        engine,
        settings,
        embedder,
        generator,
        message,
        document_ids,
        [workspace_id, curated_workspace_id(engine)],
        intent,
        history,
    )
    context = {
        "file_ids": [str(i) for i in document_ids],
        "intent": answer.intent,
        "as_of": datetime.datetime.now(datetime.UTC).date().isoformat(),
    }
    with engine.begin() as connection:
        _check_turn(
            settings,
            _last_sequence(connection, workspace_id, session_id, lock=True),
            expected_last_sequence,
        )
        ids = uuid4(), uuid4()
        connection.execute(
            sa.insert(Message),
            [
                dict(
                    id=ids[0],
                    workspace_id=workspace_id,
                    session_id=session_id,
                    sequence=expected_last_sequence + 1,
                    role="user",
                    content=message,
                    query_context=context,
                ),
                dict(
                    id=ids[1],
                    workspace_id=workspace_id,
                    session_id=session_id,
                    sequence=expected_last_sequence + 2,
                    role="assistant",
                    content=answer.text,
                    query_context=context | {"facts": answer.facts},
                ),
            ],
        )
        if expected_last_sequence == 0:
            connection.execute(
                sa.update(ChatSession)
                .where(
                    ChatSession.id == session_id, ChatSession.title == NEW_CHAT_TITLE
                )
                .values(title=" ".join(message.split())[:CHAT_TITLE_CHARS])
            )
        fragments = connection.execute(
            sa.select(
                SourceFragment.id, SourceFragment.workspace_id, Document.workspace_kind
            )
            .join(Document, SourceFragment.document_id == Document.id)
            .where(SourceFragment.id.in_([UUID(i) for i in answer.source_ids]))
        ).all()
        by_id = {str(f.id): f for f in fragments}
        if answer.source_ids:
            connection.execute(
                sa.insert(MessageEvidence),
                [
                    dict(
                        message_id=ids[1],
                        fragment_id=UUID(source),
                        workspace_id=workspace_id,
                        fragment_workspace_id=by_id[source].workspace_id,
                        fragment_workspace_kind=by_id[source].workspace_kind,
                        citation_order=order,
                    )
                    for order, source in enumerate(answer.source_ids, 1)
                ],
            )
        row = connection.execute(sa.select(Message).where(Message.id == ids[1])).one()
    return {
        "message": _message_body(row, answer.source_ids),
        "last_sequence": expected_last_sequence + 2,
    }


router = APIRouter(
    prefix="/api/v1/personal/chat", dependencies=[Depends(require_enabled)]
)


class SessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(None, min_length=1, max_length=200)


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS
        ),
    ]
    consent_version: str
    expected_last_sequence: int = Field(ge=0)
    file_ids: list[UUID] = Field([], max_length=MAX_REQUESTED_FILES)
    intent: Literal["question", "summarize"] | None = None


def get_generator(request: Request) -> GenerationProvider:
    state = request.app.state
    if not hasattr(state, "generator"):
        state.generator = build_generation_provider(state.settings)
    if state.generator is None:
        raise ApiError(503, "ai_unavailable", "Generation model is not configured")
    return state.generator


@router.post("/sessions", status_code=201, response_model=ChatSessionBody)
def create_session_route(
    body: SessionRequest,
    request: Request,
    visitor: Visitor = Depends(require_csrf),
    engine: Engine = Depends(get_engine),
) -> dict:
    return create_session(
        engine, request.app.state.settings, visitor.workspace_id, body.title
    )


@router.get("/sessions", response_model=ChatSessionList)
def list_sessions_route(
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    return list_sessions(engine, visitor.workspace_id)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session_route(
    session_id: UUID,
    visitor: Visitor = Depends(require_csrf),
    engine: Engine = Depends(get_engine),
) -> Response:
    delete_session(engine, visitor.workspace_id, session_id)
    return Response(status_code=204)


@router.get("/sessions/{session_id}/messages", response_model=ChatMessageList)
def list_messages_route(
    session_id: UUID,
    request: Request,
    after: int = Query(0, ge=0),
    limit: int | None = Query(None, ge=1),
    visitor: Visitor = Depends(require_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    return list_messages(
        engine,
        request.app.state.settings,
        visitor.workspace_id,
        session_id,
        after,
        limit,
    )


@router.post("/sessions/{session_id}/messages", response_model=ChatTurn)
def send_message_route(
    session_id: UUID,
    body: MessageRequest,
    request: Request,
    visitor: Visitor = Depends(require_csrf),
    engine: Engine = Depends(get_engine),
) -> dict:
    """Checks run cheapest first and every one precedes the provider call."""
    settings = request.app.state.settings
    if body.consent_version != settings.current_consent_version:
        raise ApiError(409, "consent_outdated", "Consent version is outdated")
    if not settings.live_ai_enabled:
        raise ApiError(503, "ai_unavailable", "Live AI is not available")
    wait = request.app.state.ai_limiter.hit(client_address(request, settings))
    if wait is not None:
        raise ApiError(
            429, "rate_limited", "Too many requests", None, {"Retry-After": str(wait)}
        )
    return send_message(
        engine,
        settings,
        get_embedder(request),
        get_generator(request),
        visitor.workspace_id,
        visitor.user_id,
        session_id,
        body.message,
        body.file_ids,
        body.expected_last_sequence,
        body.intent,
    )
