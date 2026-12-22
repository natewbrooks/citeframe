"""Deterministic test-only provider responses with recorded input."""

from app.constants import VECTOR_DIMENSIONS


class FakeEmbeddingProvider:
    def __init__(self):
        self.inputs = []

    def embed(self, texts):
        self.inputs.extend(texts)
        return [[1.0] + [0.0] * (VECTOR_DIMENSIONS - 1) for _ in texts]


class FakeGenerationProvider:
    def __init__(self, response):
        self.response = response
        self.inputs = []

    def generate(self, evidence):
        self.inputs.append(evidence)
        return self.response
