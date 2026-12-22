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

## Indexing

`index_document` (`backend/app/indexing.py`) embeds one ready, stored file of a general
kind (and, if personal, unexpired with the current consent version). Under the workspace
lock it verifies the original, then in one transaction sets `indexing` and clears the
profile and old vectors. Embedding runs outside any transaction in `EMBEDDING_BATCH_SIZE`
batches. Only when every chunk has a valid vector are all vectors and the profile written in
one commit. Any provider or vector error leaves `failed` with no vectors and no profile.
`recover_stale_indexing` fails `indexing` rows older than `OPERATION_TIMEOUT_SECONDS`.

Admin route: `POST /api/v1/documents/{id}/index` (503 `ai_unavailable` without a model).
Operator: `python -m app.operator index` (see the runbook).

## Search

`search_passages` (`backend/app/retrieval.py`) embeds the query, then does an exact cosine
search (no index) over fragments of the supplied document IDs only. A document must be in
the given workspaces, `ready`, `indexed` with the provider's profile, have a vector and,
if personal, current consent and no expiry. It returns the top 8 passages (`RETRIEVAL_TOP_K`)
plus the best passage of every file, each with at least `RETRIEVAL_MIN_SIMILARITY` (0.5, to be
tuned on the golden set). Total text is capped at `MAX_CONTEXT_TOKENS` times
`CHARS_PER_TOKEN`. Order is similarity then fragment ID. Each `Passage` carries the fragment
ID, document ID, filename and locator for citation.

## Generation

`generate_answer` (`backend/app/generation.py`) takes the resolved document IDs and one
intent. `resolve_documents` turns an empty selection into every ready sample plus the
visitor's eligible files and rejects any other ID (404). A message that equals one of
`SUMMARIZE_PHRASES` (case and punctuation ignored), or the Summarize button, means
`summarize`: the full text of the included files, refused with 422 `too_large` above
`MAX_OVERVIEW_CHARS`. Anything else is a `question`: `search_passages` plus computed fact
rows (at most `MAX_FACT_ROWS`). Findings need `findings_json`, so leaving it out removes all
finding rows and deadlines. Owner, environment and OS appear only with `inventory_xlsx`, and
asset and policy citations only with their files. With no passages and no facts the answer
is `NO_EVIDENCE_TEXT` and the model is not called.

Document text is sent between `<<<PASSAGE ...>>>` and `<<<END>>>` markers (lookalikes are
defanged) and the system prompt calls it untrusted. The model has no tools. Its reply must be
JSON `{text, source_ids}` (`responseJsonSchema`), the text is passed through `clean_text`, and
every ID must be in the evidence sent, else 502 `invalid_output`. Facts are returned from code
in `Answer.facts`, never parsed from model text. Provider errors map to 429 (`rate_limited`)
or 503. `GeminiGeneration` uses `generateContent` with the key in `x-goog-api-key` and shares
`gemini_post` with the embedding adapter. Tests use `FakeGenerationProvider`.

Chats (`backend/app/chat.py`): a personal workspace owns `chat_sessions` (limit
`MAX_CHAT_SESSIONS`, 409 `chat_limit`) and ordered `messages` (limit `MAX_TURNS_PER_SESSION`,
409 `turn_limit`). `send_message` takes `expected_last_sequence`, checks it before the provider
call and again under a session row lock at commit (409 `stale_sequence`), and stores the user
and assistant pair with its `message_evidence` in one transaction, or nothing. No transaction is
open during the provider call. Each message's `query_context` records `file_ids`, `intent` and
`as_of`, and the assistant's also the `facts` rows. Earlier turns are sent as context only when
every file they used is still included, newest first within a quarter of the context budget.
Messages are listed after a sequence with `last_sequence` for the whole chat.
