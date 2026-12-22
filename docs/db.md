# Database

The planned PostgreSQL schema separates identity, evidence, facts, and chat.
No migrations have been implemented or executed in this repository yet.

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

Composite foreign keys will enforce workspace and source-kind consistency.
Unique canonical keys reject overlapping imports. Missing network or policy
means unknown. Source deletion must respect retained facts and citations.
Authorization remains a server responsibility in addition to SQL constraints.
Document counts and optional retention are deployment policies, not fixed SQL
limits. Stored timestamps use the database clock; calendar dates use date types.
