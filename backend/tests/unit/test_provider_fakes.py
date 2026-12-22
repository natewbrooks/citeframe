"""Fakes record orchestration input; they do not claim semantic quality."""

from app.constants import VECTOR_DIMENSIONS
from tests.fakes import FakeEmbeddingProvider, FakeGenerationProvider


def test_providers_are_deterministic_and_record_inputs():
    embeddings = FakeEmbeddingProvider()
    first = embeddings.embed(["synthetic text"])
    assert first == embeddings.embed(["synthetic text"])
    assert len(first[0]) == VECTOR_DIMENSIONS
    assert embeddings.inputs == ["synthetic text", "synthetic text"]
    generator = FakeGenerationProvider({"text": "test answer", "source_ids": []})
    assert generator.generate([]) == {"text": "test answer", "source_ids": []}
    assert generator.inputs == [[]]
