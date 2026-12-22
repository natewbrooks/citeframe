"""Opt-in synthetic smoke. Needs `GEMINI_API_KEY` and `EMBEDDING_MODEL`."""

import os

import pytest
from app.constants import VECTOR_DIMENSIONS
from app.embeddings import build_embedding_provider
from app.settings import load_settings

pytestmark = pytest.mark.skipif(
    not (os.environ.get("GEMINI_API_KEY") and os.environ.get("EMBEDDING_MODEL")),
    reason="live Gemini credentials are not set",
)


def test_synthetic_document_and_query_vectors():
    provider = build_embedding_provider(load_settings(dict(os.environ)))
    document = provider.embed_documents(["Critical findings are patched in 7 days."])
    query = provider.embed_query("How fast are critical findings patched?")
    assert len(document[0]) == len(query) == VECTOR_DIMENSIONS
