"""Domain contracts and immutable operational defaults, separate from migrations."""

import datetime
import re
from pathlib import Path
from types import MappingProxyType

VECTOR_DIMENSIONS = 768
# Bump when the task types or normalization change so old vectors stop matching.
EMBEDDING_PROFILE_VERSION = "v1"

# Retrieval: passages overall, minimum cosine similarity, and a rough text budget.
RETRIEVAL_TOP_K = 8
RETRIEVAL_MIN_SIMILARITY = 0.5
CHARS_PER_TOKEN = 3

# A message equal to one of these (case, punctuation and spacing ignored) summarizes.
SUMMARIZE_PHRASES = (
    "summarize",
    "summarize this file",
    "summarize this document",
    "summarize these files",
    "summarize the selected files",
    "summarize the files",
    "give me a summary",
    "give me an overview",
    "overview",
)
NEW_CHAT_TITLE = "New chat"
CHAT_TITLE_CHARS = 60
MAX_MESSAGE_CHARS = 16_000
MAX_REQUESTED_FILES = 100
# Earlier turns get at most this share of the context text budget.
HISTORY_SHARE = 4
NO_EVIDENCE_TEXT = (
    "I could not find relevant passages in the selected files. "
    "Try Summarize or include more files."
)

# Visitor session cookie (host-only via the prefix) and CSRF header.
SESSION_COOKIE_NAME = "__Host-citeframe_session"
CSRF_HEADER_NAME = "X-CSRF-Token"
RATE_LIMIT_WINDOW_SECONDS = 3_600
# Bundled CC0 IP-to-country file (sapics/ip-location-db geo-whois-asn-country).
COUNTRY_DATABASE_PATH = Path(__file__).parent / "data" / "ip-country.mmdb"
REGION_COUNTRIES = MappingProxyType(
    {
        "EEA": (
            "AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO "
            "SK SI ES SE IS LI NO"
        ).split(),
        "UK": ["GB"],
        "CH": ["CH"],
    }
)

# Distinct advisory lock key namespaces (int4).
WORKSPACE_LOCK_NAMESPACE = 1
PERMIT_LOCK_NAMESPACE = 2

SEVERITIES = ("critical", "high", "medium", "low")
ENVIRONMENTS = ("production", "development", "test", "staging")
# Canonical host and finding keys, matching the database checks.
KEY_PATTERNS = MappingProxyType(
    {
        "hostname": re.compile(r"[A-Z0-9][A-Z0-9.-]{0,252}"),
        "finding_code": re.compile(r"[A-Z0-9][A-Z0-9.-]{0,99}"),
    }
)
REMEDIATION_DAYS = (1, 3650)
STATUSES = ("open", "resolved")
DISCOVERY_DATES = (datetime.date(1900, 1, 1), datetime.date(2100, 12, 31))
FINDING_FIELDS = (
    "finding_code",
    "hostname",
    "title",
    "severity",
    "discovered_on",
    "status",
)
TEXT_LIMITS = MappingProxyType({"owner": 200, "os": 200, "segment": 100})
INVENTORY_SHEET = "Assets"
INVENTORY_HEADERS = ("hostname", "environment", "owner", "os")
NETWORK_ATTRIBUTES = ("hostname", "segment", "externally_accessible")

GENERAL_KINDS = ("pdf", "word", "spreadsheet", "text")
# Per cleanup run: files handled and usage counters kept (days).
CLEANUP_BATCH = 100
COUNTER_RETENTION_DAYS = 2
# Visitor uploads: the kind comes from the extension, never from the client.
PERSONAL_EXTENSIONS = MappingProxyType(
    {".pdf": "pdf", ".docx": "word", ".xlsx": "spreadsheet", ".txt": "text"}
)
# Fragment kind stored for each general document kind.
GENERAL_FRAGMENT_KINDS = MappingProxyType(
    {
        "pdf": "pdf_text",
        "word": "word_text",
        "spreadsheet": "sheet_rows",
        "text": "text_block",
    }
)
CURATED_KINDS = ("inventory_xlsx", "network_xml", "findings_json", "policy_yaml")
# Seed order: inventory before network and findings, policy before findings.
SEED_ORDER = ("inventory_xlsx", "network_xml", "policy_yaml", "findings_json", "pdf")
# Server-assigned media type per document kind. Client values are never stored.
MEDIA_TYPES = MappingProxyType(
    {
        "pdf": "application/pdf",
        "word": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "spreadsheet": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "text": "text/plain",
        "inventory_xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "network_xml": "application/xml",
        "findings_json": "application/json",
        "policy_yaml": "application/yaml",
    }
)

DEFAULTS = MappingProxyType(
    {
        "app_mode": "self_hosted",
        "database_url": None,
        "database_connect_timeout_seconds": 3,
        "admin_api_enabled": False,
        "admin_token": None,
        "gemini_api_key": None,
        "gemini_tier": None,
        "generation_model": None,
        "embedding_model": None,
        "privacy_contact_email": None,
        "current_consent_version": None,
        "consent_notice": None,
        "session_secret": None,
        "csrf_secret": None,
        "allowed_origin": None,
        "trusted_proxy_hosts": (),
        "ai_blocked_regions": None,
        "public_curated_enabled": False,
        "demo_fixtures_enabled": False,
        "visitor_workspaces_enabled": False,
        "max_documents_per_user": None,
        "document_retention_hours": None,
        "cleanup_interval_minutes": 60,
        "session_ttl_hours": 168,
        "daily_uploads_per_user": None,
        "daily_ai_jobs_per_user": None,
        "daily_uploads_global": None,
        "daily_ai_jobs_global": None,
        "max_concurrent_operations": None,
        "per_client_hourly_sessions": None,
        "per_client_hourly_uploads": None,
        "per_client_hourly_ai_jobs": None,
        "max_overview_chars": 400_000,
        "max_fact_rows": 50,
        "max_upload_bytes": 20 * 1024 * 1024,
        "max_pdf_pages": 100,
        "max_extracted_chars": 200_000,
        "max_document_chunks": 240,
        "max_chat_sessions": None,
        "max_turns_per_session": None,
        "max_context_tokens": 16_384,
        "provider_context_token_limit": 32_768,
        "max_output_tokens": 2_048,
        "model_timeout_seconds": 60,
        "model_max_retries": 1,
        "embedding_batch_size": 16,
        "parser_timeout_seconds": 30,
        "operation_timeout_seconds": 300,
        "orphan_grace_seconds": 3_600,
        "parser_memory_bytes": 512 * 1024 * 1024,
        "max_request_bytes": 21 * 1024 * 1024,
        "max_temp_bytes": 100 * 1024 * 1024,
        "max_decompressed_bytes": 100 * 1024 * 1024,
        "max_archive_entries": 2_000,
        "max_xml_depth": 32,
        "max_xml_nodes": 20_000,
        "max_spreadsheet_rows": 20_000,
        "max_spreadsheet_columns": 200,
        "max_spreadsheet_cells": 1_000_000,
        "chunk_chars": 1_200,
        "chunk_overlap_chars": 200,
        "pagination_default_count": 25,
        "pagination_max_count": 100,
        "export_max_rows": 1_000,
        "storage_backend": "local",
        "local_storage_path": "/app/originals",
        "fixtures_path": str(Path(__file__).parents[2] / "fixtures"),
        "static_path": None,
        "storage_timeout_seconds": 15,
        "storage_max_retries": 1,
        "s3_endpoint": None,
        "s3_region": None,
        "s3_bucket": None,
        "s3_access_key": None,
        "s3_secret_key": None,
    }
)

DEMO_DEFAULTS = MappingProxyType(
    {
        "ai_blocked_regions": ("EEA", "UK", "CH", "unknown"),
        "public_curated_enabled": True,
        "demo_fixtures_enabled": True,
        "visitor_workspaces_enabled": True,
        "max_documents_per_user": 2,
        "document_retention_hours": 6,
        "cleanup_interval_minutes": 15,
        "session_ttl_hours": 6,
        "daily_uploads_per_user": 5,
        "daily_ai_jobs_per_user": 20,
        "daily_uploads_global": 50,
        "daily_ai_jobs_global": 100,
        "max_concurrent_operations": 3,
        "per_client_hourly_sessions": 5,
        "per_client_hourly_uploads": 10,
        "per_client_hourly_ai_jobs": 30,
        "max_overview_chars": 150_000,
        "max_upload_bytes": 5 * 1024 * 1024,
        "max_pdf_pages": 20,
        "max_extracted_chars": 60_000,
        "max_document_chunks": 80,
        "max_chat_sessions": 5,
        "max_turns_per_session": 20,
        "max_context_tokens": 8_192,
        "max_output_tokens": 1_024,
        "model_timeout_seconds": 30,
        "parser_timeout_seconds": 15,
        "max_request_bytes": 6 * 1024 * 1024,
        "max_temp_bytes": 30 * 1024 * 1024,
        "max_decompressed_bytes": 30 * 1024 * 1024,
    }
)

DEMO_REQUIRED_CAPS = (
    "max_documents_per_user",
    "document_retention_hours",
    "daily_uploads_per_user",
    "daily_ai_jobs_per_user",
    "daily_uploads_global",
    "daily_ai_jobs_global",
    "max_concurrent_operations",
    "per_client_hourly_sessions",
    "per_client_hourly_uploads",
    "per_client_hourly_ai_jobs",
    "max_chat_sessions",
    "max_turns_per_session",
)

# Recorded examples are valid only for this exact fixture file and result set.
DEMO_EXAMPLES = (
    {
        "id": "overdue-critical-production",
        "question": "Which critical production findings are overdue?",
        "filters": {
            "severity": "critical",
            "environment": "production",
            "overdue": True,
        },
        "fixture": "findings.json",
        "sha256": "6f17dd237d70b5fb5cbf23f63fd486ac4b2be83abf8ccad1d85d59ce3e76d4a4",
        "finding_codes": ("F-001",),
        "explanation": "F-001 on WEB-01 is the only critical production finding past its deadline.",
    },
    {
        "id": "overdue-open",
        "question": "Which open findings are overdue?",
        "filters": {"overdue": True},
        "fixture": "findings.json",
        "sha256": "6f17dd237d70b5fb5cbf23f63fd486ac4b2be83abf8ccad1d85d59ce3e76d4a4",
        "finding_codes": ("F-001", "F-003"),
        "explanation": "F-001 and F-003 are open past their policy deadline.",
    },
)
