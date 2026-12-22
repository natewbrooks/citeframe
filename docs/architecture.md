# Architecture

Citeframe will use one FastAPI backend and one React/TypeScript frontend.
Production serves both from the same origin. PostgreSQL stores validated facts,
provenance, visitor workspaces, chat turns, and pgvector embeddings.

The ingestion pipeline validates files, preserves original bytes, extracts
located fragments, normalizes records, and commits each file transactionally.
Python and SQL compute deadlines; generated explanations cannot replace facts.
A failed import must not leave partial canonical records.

Retrieval supplies eligible evidence to Gemini. Answers cite evidence actually
sent to the provider. Citations locate sources; they do not prove prose true.
Missing model configuration leaves deterministic functionality available.

Operations that mutate or consume workspace content (`backend/app/workflow.py`)
hold a nonblocking PostgreSQL session advisory lock per workspace, after an
optional nonblocking permit from `MAX_CONCURRENT_OPERATIONS` slots. They use a
dedicated direct connection with short transactions, release in `finally` and never
reconnect to write after a lost lock. Busy raises `OperationBusy`. Advisory locks
are cooperative, so every mutation path must use them. `run_bounded` kills a child
process group on timeout.

Shared synthetic samples are read-only. Anonymous visitors receive isolated
cookie-backed workspaces. Selected files scope both retrieval and history;
an empty selection means all eligible listed files.

Deployment targets Railway with a UBI-based application image, private
PostgreSQL and private S3-compatible originals. None is implemented yet.
