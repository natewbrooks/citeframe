"""Exact cosine search over the allowed, indexed fragments."""

import datetime
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import Engine

from app.constants import (
    CHARS_PER_TOKEN,
    RETRIEVAL_MIN_SIMILARITY,
    RETRIEVAL_TOP_K,
)
from app.embeddings import EmbeddingError, EmbeddingProvider
from app.indexing import embedding_api_error
from app.models import Document, SourceFragment
from app.settings import Settings


@dataclass(frozen=True)
class Passage:
    fragment_id: UUID
    document_id: UUID
    filename: str
    locator: str
    content: str
    similarity: float


def merge_passages(
    top: list[Passage], best_per_file: list[Passage], max_chars: int
) -> list[Passage]:
    """Top passages first, then each file's best. Stops adding at the text budget.

    The result is ordered by similarity, ties by fragment ID.
    """
    chosen, seen, used = [], set(), 0
    for passage in top + best_per_file:
        if passage.fragment_id in seen:
            continue
        if chosen and used + len(passage.content) > max_chars:
            continue
        seen.add(passage.fragment_id)
        chosen.append(passage)
        used += len(passage.content)
    return sorted(chosen, key=lambda p: (-p.similarity, p.fragment_id))


def document_filters(
    settings: Settings,
    document_ids: Sequence[UUID] | None,
    workspace_ids: Sequence[UUID],
) -> list:
    """Allowed, ready documents: personal ones need current consent and no expiry.
    `document_ids=None` means any document in the workspaces."""
    return [
        *([] if document_ids is None else [Document.id.in_(document_ids)]),
        Document.workspace_id.in_(workspace_ids),
        Document.status == "ready",
        sa.or_(
            Document.workspace_kind == "curated",
            sa.and_(
                Document.consent_version == settings.current_consent_version,
                sa.or_(
                    Document.expires_at.is_(None),
                    Document.expires_at > datetime.datetime.now(datetime.UTC),
                ),
            ),
        ),
    ]


def search_passages(
    engine: Engine,
    settings: Settings,
    provider: EmbeddingProvider,
    query: str,
    document_ids: Sequence[UUID],
    workspace_ids: Sequence[UUID],
) -> list[Passage]:
    """Top 8 relevant passages plus the best relevant one per allowed file.

    Only ready, indexed documents with the provider's profile, in the given
    workspaces and ID list, with a vector, current consent and no expiry pass.
    """
    if not document_ids:
        return []
    try:
        vector = provider.embed_query(query)
    except EmbeddingError as error:
        raise embedding_api_error(error) from None
    distance = SourceFragment.embedding.cosine_distance(vector)
    eligible = [
        *document_filters(settings, document_ids, workspace_ids),
        Document.index_status == "indexed",
        Document.embedding_profile == provider.profile,
        SourceFragment.embedding.is_not(None),
        distance <= 1 - RETRIEVAL_MIN_SIMILARITY,
    ]
    query_rows = (
        sa.select(
            SourceFragment.id,
            SourceFragment.document_id,
            Document.filename,
            SourceFragment.locator,
            SourceFragment.content,
            (1 - distance).label("similarity"),
        )
        .join(
            Document,
            sa.and_(
                SourceFragment.document_id == Document.id,
                SourceFragment.workspace_id == Document.workspace_id,
            ),
        )
        .where(*eligible)
    )
    top = query_rows.order_by(distance, SourceFragment.id).limit(RETRIEVAL_TOP_K)
    best = query_rows.order_by(
        SourceFragment.document_id, distance, SourceFragment.id
    ).distinct(SourceFragment.document_id)
    with engine.connect() as connection:
        found = [
            [Passage(*row) for row in connection.execute(statement)]
            for statement in (top, best)
        ]
    return merge_passages(
        *found, max_chars=settings.max_context_tokens * CHARS_PER_TOKEN
    )
