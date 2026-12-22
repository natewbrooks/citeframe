"""Deterministic test-only provider responses with recorded input."""

import hashlib
import math

from app.constants import VECTOR_DIMENSIONS


class FakeEmbeddingProvider:
    """Deterministic unit vectors from a text hash. Records document and query input."""

    profile = "fake/test/768"

    def __init__(self):
        self.inputs = []
        self.queries = []

    def vector(self, text):
        seed = hashlib.sha256(text.encode()).digest()
        values = [seed[i % len(seed)] + 1 + i for i in range(VECTOR_DIMENSIONS)]
        norm = math.sqrt(sum(v * v for v in values))
        return [v / norm for v in values]

    def embed_documents(self, texts):
        self.inputs.extend(texts)
        return [self.vector(t) for t in texts]

    def embed_query(self, text):
        self.queries.append(text)
        return self.vector(text)


class FakeGenerationProvider:
    def __init__(self, response):
        self.response = response
        self.inputs = []

    def generate(self, evidence):
        self.inputs.append(evidence)
        return self.response
