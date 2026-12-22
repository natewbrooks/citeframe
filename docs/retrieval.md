# Retrieval

Embeddings (`backend/app/embeddings.py`) sit behind the `EmbeddingProvider` interface:
`embed_documents`, `embed_query` and a `profile` string. `GeminiEmbeddings` calls the
Gemini REST `batchEmbedContents` endpoint with the standard library, so there is no
SDK dependency. Documents use task type `RETRIEVAL_DOCUMENT` and queries
`RETRIEVAL_QUERY`. Output is requested at 768 dimensions (`VECTOR_DIMENSIONS`, a
schema contract) and L2 normalized here, because reduced-size Gemini vectors are not
unit length.

Every vector is checked for exact length, finite numbers and a nonzero norm, else
`EmbeddingError("invalid_vector")`. Requests use `MODEL_TIMEOUT_SECONDS`, batches of
`EMBEDDING_BATCH_SIZE` and at most `MODEL_MAX_RETRIES` retries on timeouts and 5xx. A
429 stops at once (`rate_limited`). Errors carry only a safe code, never the key.

The profile is `gemini/{model}/768/retrieval-document-query-v1/l2`. Bump
`EMBEDDING_PROFILE_VERSION` when task types or normalization change. Indexing stores it
on a document only after all chunks are embedded, and retrieval only matches vectors with
the current profile.

`build_embedding_provider` returns `None` without `GEMINI_API_KEY` and `EMBEDDING_MODEL`:
the capability is off, never faked. Tests use `FakeEmbeddingProvider` and a local HTTP
server. The opt-in live smoke is `GEMINI_API_KEY=... EMBEDDING_MODEL=... uv run --project
backend --frozen pytest backend/tests/live`, never run in CI.
