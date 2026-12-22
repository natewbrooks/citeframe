"""Fakes record orchestration input; they do not claim semantic quality."""

from app.constants import VECTOR_DIMENSIONS
from tests.fakes import FakeEmbeddingProvider, FakeGenerationProvider


def test_providers_are_deterministic_and_record_inputs():
    embeddings = FakeEmbeddingProvider()
    first = embeddings.embed_documents(["synthetic text"])
    assert first == embeddings.embed_documents(["synthetic text"])
    assert first[0] == embeddings.embed_query("synthetic text")
    assert len(first[0]) == VECTOR_DIMENSIONS
    assert embeddings.inputs == ["synthetic text", "synthetic text"]
    assert embeddings.queries == ["synthetic text"]
    generator = FakeGenerationProvider('{"text": "test answer", "source_ids": []}')
    assert generator.generate("s", "p") == '{"text": "test answer", "source_ids": []}'
    assert generator.inputs == [("s", "p")]
