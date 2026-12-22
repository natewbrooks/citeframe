"""Operator commands: `python -m app.operator seed | verify | index | reset --confirm`."""

import argparse
import sys
from pathlib import Path

import sqlalchemy as sa

from app.database import create_database_engine
from app.embeddings import build_embedding_provider
from app.errors import ApiError
from app.indexing import index_document, recover_stale_indexing
from app.models import Document
from app.seed import reset_curated, seed_curated, verify_fixtures
from app.settings import load_settings
from app.storage import build_object_store


def index_command(engine, store, settings) -> int:
    """Index the curated PDFs that lack current vectors. Repeat runs do nothing."""
    provider = build_embedding_provider(settings)
    if provider is None:
        print("embedding model is not configured", file=sys.stderr)
        return 1
    recover_stale_indexing(engine, settings)
    with engine.connect() as connection:
        docs = connection.execute(
            sa.select(Document.id, Document.index_status, Document.embedding_profile)
            .where(
                Document.workspace_kind == "curated",
                Document.document_kind == "pdf",
                Document.status == "ready",
            )
            .order_by(Document.created_at, Document.id)
        ).all()
    if not docs:
        print("no sample PDF to index", file=sys.stderr)
        return 1
    for doc in docs:
        if (doc.index_status, doc.embedding_profile) != ("indexed", provider.profile):
            try:
                index_document(engine, store, settings, provider, doc.id)
            except ApiError as error:
                print(error.message, file=sys.stderr)
                return 1
    print(f"indexed {len(docs)} PDFs")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.operator")
    parser.add_argument("command", choices=("seed", "verify", "index", "reset"))
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="required for reset: deletes all curated data",
    )
    args = parser.parse_args(argv)
    if args.command == "reset" and not args.confirm:
        parser.error("reset requires --confirm")
    settings = load_settings()
    engine, store = create_database_engine(settings), build_object_store(settings)
    try:
        if args.command == "reset":
            print(f"removed {reset_curated(engine, store, settings, True)} documents")
        if args.command == "index":
            return index_command(engine, store, settings)
        if args.command != "verify":
            seed_curated(engine, store, settings, Path(settings.fixtures_path))
        problems = verify_fixtures(engine, settings, store)
    except (ApiError, ValueError, OSError) as error:
        problems = [getattr(error, "message", None) or str(error)]
    for problem in problems:
        print(problem, file=sys.stderr)
    print("fixtures ok" if not problems else "fixtures NOT ready")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
