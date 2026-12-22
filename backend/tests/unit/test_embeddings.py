"""Gemini adapter against a local HTTP server. No provider calls."""

import math
import time

import pytest
from app.constants import VECTOR_DIMENSIONS
from app.embeddings import (
    EmbeddingError,
    GeminiEmbeddings,
    build_embedding_provider,
    embedding_profile,
    normalize_vector,
)
from app.settings import load_settings

GOOD = [3.0, 4.0] + [0.0] * (VECTOR_DIMENSIONS - 2)


def provider(server, retries=0, timeout=2, batch=2):
    return GeminiEmbeddings(
        "key-123",
        "m-1",
        timeout,
        batch,
        retries,
        f"http://127.0.0.1:{server.server_port}",
    )


def echo(body):
    return {"embeddings": [{"values": GOOD} for _ in body["requests"]]}


def test_documents_and_queries_use_explicit_task_types(server):
    server.replies = [(200, echo, 0)]
    client = provider(server)
    vectors = client.embed_documents(["a", "b", "c"])
    assert len(vectors) == 3 and len(server.requests) == 2
    path, headers, body = server.requests[0]
    assert path == "/models/m-1:batchEmbedContents"
    assert headers["x-goog-api-key"] == "key-123"
    request = body["requests"][0]
    assert request["taskType"] == "RETRIEVAL_DOCUMENT"
    assert request["outputDimensionality"] == VECTOR_DIMENSIONS
    assert request["model"] == "models/m-1"
    client.embed_query("q")
    assert server.requests[-1][2]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"
    assert vectors[0][:2] == [0.6, 0.8]
    assert math.isclose(math.fsum(v * v for v in vectors[0]), 1.0)
    assert client.profile == embedding_profile("m-1")


@pytest.mark.parametrize(
    "reply",
    [
        {"embeddings": [{"values": [1.0, 2.0]}]},
        {"embeddings": [{"values": [0.0] * VECTOR_DIMENSIONS}]},
        {"embeddings": [{"values": [1.0] * (VECTOR_DIMENSIONS - 1) + ["x"]}]},
        {"embeddings": [{"values": [1.0] * (VECTOR_DIMENSIONS - 1) + [True]}]},
        {"embeddings": [{}]},
        {"embeddings": []},
        {"embeddings": "no"},
        {"other": 1},
        [],
    ],
)
def test_malformed_replies_are_rejected(server, reply):
    server.replies = [(200, reply, 0)]
    with pytest.raises(EmbeddingError) as error:
        provider(server).embed_query("q")
    assert error.value.code == "invalid_vector"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 1e200])
def test_nonfinite_and_overflowing_vectors_are_rejected(bad):
    with pytest.raises(EmbeddingError):
        normalize_vector([bad] + [1.0] * (VECTOR_DIMENSIONS - 1))


def test_timeout_is_bounded(server):
    server.replies = [(200, echo, 1.5)]
    started = time.monotonic()
    with pytest.raises(EmbeddingError) as error:
        provider(server, timeout=0.2).embed_query("q")
    assert error.value.code == "timeout" and time.monotonic() - started < 1.5


def test_retries_server_errors_but_not_rate_limits(server):
    server.replies = [(503, {}, 0), (200, echo, 0)]
    assert len(provider(server, retries=1).embed_query("q")) == VECTOR_DIMENSIONS
    assert len(server.requests) == 2
    server.requests.clear()
    server.replies = [(429, {}, 0), (200, echo, 0)]
    with pytest.raises(EmbeddingError) as error:
        provider(server, retries=1).embed_query("q")
    assert error.value.code == "rate_limited" and len(server.requests) == 1
    server.requests.clear()
    server.replies = [(503, {}, 0)]
    with pytest.raises(EmbeddingError) as error:
        provider(server, retries=1).embed_query("q")
    assert error.value.code == "unavailable" and len(server.requests) == 2


def test_missing_key_or_model_disables_the_provider():
    assert build_embedding_provider(load_settings({})) is None
    assert build_embedding_provider(load_settings({"GEMINI_API_KEY": "k"})) is None
    ready = load_settings({"GEMINI_API_KEY": "k", "EMBEDDING_MODEL": "m-1"})
    assert build_embedding_provider(ready).profile == embedding_profile("m-1")
    assert "k" not in embedding_profile("m-1").split("/")
