"""Embedding provider interface and the Gemini REST adapter. Never faked here."""

import json
import math
import urllib.error
import urllib.request
from typing import Protocol

from app.constants import EMBEDDING_PROFILE_VERSION, VECTOR_DIMENSIONS
from app.settings import Settings

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class EmbeddingError(Exception):
    """Safe `code`: `timeout`, `rate_limited`, `unavailable` or `invalid_vector`."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class EmbeddingProvider(Protocol):
    profile: str

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def embedding_profile(model: str) -> str:
    """Stored on a document only after every chunk is embedded."""
    return (
        f"gemini/{model}/{VECTOR_DIMENSIONS}/"
        f"retrieval-document-query-{EMBEDDING_PROFILE_VERSION}/l2"
    )


def normalize_vector(values) -> list[float]:
    """Unit-length copy. Rejects a wrong length, non-number, nonfinite or zero vector."""
    if (
        not isinstance(values, list)
        or len(values) != VECTOR_DIMENSIONS
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
    ):
        raise EmbeddingError("invalid_vector")
    norm = math.sqrt(math.fsum(v * v for v in values))
    if not math.isfinite(norm) or norm == 0:
        raise EmbeddingError("invalid_vector")
    return [v / norm for v in values]


def gemini_post(
    url: str,
    api_key: str,
    body: dict,
    timeout: float,
    max_retries: int,
    error_class: type[Exception],
) -> dict:
    """POST JSON with bounded retries on timeouts and 5xx. A 429 stops at once.

    Raises `error_class` with `timeout`, `rate_limited` or `unavailable`.
    """
    request = urllib.request.Request(
        url,
        json.dumps(body).encode(),
        {"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    error = error_class("unavailable")
    for _ in range(max_retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                return json.loads(reply.read())
        except urllib.error.HTTPError as failure:
            if failure.code == 429:
                raise error_class("rate_limited") from None
            if failure.code < 500:
                raise error_class("unavailable") from None
        except (OSError, ValueError) as failure:
            reason = getattr(failure, "reason", failure)
            if isinstance(reason, TimeoutError):
                error = error_class("timeout")
    raise error


class GeminiEmbeddings:
    """`batchEmbedContents` with explicit task types and 768 output dimensions."""

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float,
        batch_size: int,
        max_retries: int,
        base_url: str = GEMINI_BASE_URL,
    ):
        self.api_key, self.model, self.base_url = api_key, model, base_url
        self.timeout, self.batch_size = timeout_seconds, batch_size
        self.max_retries = max_retries
        self.profile = embedding_profile(model)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out = []
        for start in range(0, len(texts), self.batch_size):
            out += self._embed(texts[start : start + self.batch_size], "DOCUMENT")
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "QUERY")[0]

    def _embed(self, texts: list[str], task: str) -> list[list[float]]:
        body = {
            "requests": [
                {
                    "model": f"models/{self.model}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": f"RETRIEVAL_{task}",
                    "outputDimensionality": VECTOR_DIMENSIONS,
                }
                for text in texts
            ]
        }
        reply = self._post(body)
        embeddings = reply.get("embeddings") if isinstance(reply, dict) else None
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise EmbeddingError("invalid_vector")
        return [
            normalize_vector(e.get("values") if isinstance(e, dict) else None)
            for e in embeddings
        ]

    def _post(self, body: dict) -> dict:
        return gemini_post(
            f"{self.base_url}/models/{self.model}:batchEmbedContents",
            self.api_key,
            body,
            self.timeout,
            self.max_retries,
            EmbeddingError,
        )


def build_embedding_provider(settings: Settings) -> EmbeddingProvider | None:
    """None without a key and model: the capability is off, never faked."""
    if not (settings.gemini_api_key and settings.embedding_model):
        return None
    return GeminiEmbeddings(
        settings.gemini_api_key.get_secret_value(),
        settings.embedding_model,
        settings.model_timeout_seconds,
        settings.embedding_batch_size,
        settings.model_max_retries,
    )
