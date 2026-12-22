# Database

PostgreSQL separates identity, evidence, facts and chat. The first four migrations implement identity, workspaces, documents, source
fragments, canonical facts and chat provenance. SQLAlchemy 2.0.59 and Alembic 1.20.1 are locked dependencies. PostgreSQL 16 and pgvector 1.0.0 are pinned in `docker-compose.yml` and asserted by integration tests.

| Entities | Responsibility and relationships |
| --- | --- |
| users, workspaces | Anonymous visitors own one personal workspace; one shared curated workspace has no owner. |
| auth_sessions | Expiring hashed cookie tokens belong to visitors. |
| usage_counters | Optional per-visitor and global daily accounting; no content. |
| documents | Originals, lifecycle, consent, optional expiry, and index profile belong to a workspace. |
| source_fragments | Ordered, located evidence belongs to one document; general text may have a vector. |
| assets, asset_network | Inventory and optional network observations share a workspace and typed source evidence. |
| findings, policy_rules | Findings reference assets; severity policy supplies calendar-day deadlines when present. |
| chat_sessions, messages | Personal chats contain ordered user/assistant pairs. |
| message_evidence | Assistant citations reference own-workspace or shared curated fragments. |

Composite foreign keys enforce document workspace and source-kind consistency.
Unique canonical keys reject overlapping imports. Missing network or policy
means unknown. Source deletion must respect retained facts and citations.
Authorization remains a server responsibility in addition to SQL constraints.
Document counts and optional retention are deployment policies, not fixed SQL
limits. A BEFORE UPDATE trigger sets document updated_at to the greater of
database now() and its prior value, ignoring app-supplied timestamps. Calendar
dates use date types. Fragment vectors have 768 dimensions; only general-file
fragments accept vectors. Deleting a document cascades to its fragments.

`backend/app/models.py` defines current metadata. Named migration operations live
in `backend/alembic/versions/`; migrations create the vector extension and one
curated workspace. Global usage rows use a NULL user with NULLS NOT DISTINCT
uniqueness. A partial unique index allows at most one curated workspace; the
migration supplies its initial row. Ownership CHECKs do not authorize requests.

After `make dev`, run `make migrate`. Run `make test-integration` for direct SQL
constraint, seed, metadata and initial downgrade/upgrade tests in disposable
PostgreSQL. Downgrades are destructive and intended for controlled recovery or
disposable testing; automatic production rollback is not configured.

Readiness requires the vector extension, the schema at the Alembic head and
exactly one curated workspace. Run `backend/runtime_role.sql` as the migration
owner to grant the `citeframe_runtime` role data access without DDL or
migration-version writes. Run `make migrate` before readiness is expected.
