"""Resolve defaults, deployment profile and explicit environment overrides."""

import os
from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from app.constants import DEFAULTS, DEMO_DEFAULTS, DEMO_REQUIRED_CAPS

Positive = Annotated[int, Field(gt=0)]
Nonnegative = Annotated[int, Field(ge=0)]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    app_mode: Literal["self_hosted", "demo"]
    database_url: SecretStr | None
    database_connect_timeout_seconds: Positive
    admin_api_enabled: bool
    admin_token: SecretStr | None
    gemini_api_key: SecretStr | None
    gemini_tier: Literal["free", "paid"] | None
    generation_model: str | None
    embedding_model: str | None
    privacy_contact_email: str | None
    current_consent_version: str | None
    consent_notice: str | None
    session_secret: SecretStr | None
    csrf_secret: SecretStr | None
    allowed_origin: str | None
    trusted_proxy_hosts: tuple[str, ...]
    ai_blocked_regions: tuple[str, ...] | None
    public_curated_enabled: bool
    demo_fixtures_enabled: bool
    visitor_workspaces_enabled: bool
    max_documents_per_user: Positive | None
    document_retention_hours: Positive | None
    cleanup_interval_minutes: Positive
    session_ttl_hours: Positive
    daily_uploads_per_user: Positive | None
    daily_ai_jobs_per_user: Positive | None
    daily_uploads_global: Positive | None
    daily_ai_jobs_global: Positive | None
    max_concurrent_operations: Positive | None
    per_client_hourly_sessions: Positive | None
    per_client_hourly_uploads: Positive | None
    per_client_hourly_ai_jobs: Positive | None
    max_overview_chars: Positive
    max_fact_rows: Positive
    max_upload_bytes: Positive
    max_pdf_pages: Positive
    max_extracted_chars: Positive
    max_document_chunks: Positive
    max_chat_sessions: Positive | None
    max_turns_per_session: Positive | None
    max_context_tokens: Positive
    provider_context_token_limit: Positive
    max_output_tokens: Positive
    model_timeout_seconds: Positive
    model_max_retries: Nonnegative
    embedding_batch_size: Positive
    parser_timeout_seconds: Positive
    operation_timeout_seconds: Positive
    orphan_grace_seconds: Positive
    parser_memory_bytes: Positive
    max_request_bytes: Positive
    max_temp_bytes: Positive
    max_decompressed_bytes: Positive
    max_archive_entries: Positive
    max_xml_depth: Positive
    max_xml_nodes: Positive
    max_spreadsheet_rows: Positive
    max_spreadsheet_columns: Positive
    max_spreadsheet_cells: Positive
    chunk_chars: Positive
    chunk_overlap_chars: Nonnegative
    pagination_default_count: Positive
    pagination_max_count: Positive
    export_max_rows: Positive
    storage_backend: Literal["local", "s3"]
    local_storage_path: str
    fixtures_path: str
    static_path: str | None
    storage_timeout_seconds: Positive
    storage_max_retries: Nonnegative
    s3_endpoint: str | None
    s3_region: str | None
    s3_bucket: str | None
    s3_access_key: SecretStr | None
    s3_secret_key: SecretStr | None

    @model_validator(mode="after")
    def validate_limits(self) -> "Settings":
        if self.app_mode == "demo":
            if self.admin_api_enabled:
                raise ValueError("Demo mode forbids admin mutations")
            if not set(DEMO_DEFAULTS["ai_blocked_regions"]).issubset(
                self.ai_blocked_regions or ()
            ):
                raise ValueError("Demo free-tier region exclusions cannot be removed")
            if self.gemini_tier not in (None, "free"):
                raise ValueError(
                    "Demo privacy disclosure supports the free Gemini tier only"
                )
            if any(getattr(self, name) is None for name in DEMO_REQUIRED_CAPS):
                raise ValueError(
                    "Demo count, retention, budget and concurrency caps must be finite"
                )
        if self.admin_api_enabled and not self.admin_token:
            raise ValueError("Admin API requires an explicit token")
        if (
            self.max_context_tokens + self.max_output_tokens
            > self.provider_context_token_limit
        ):
            raise ValueError(
                "Context and output exceed the configured provider token limit"
            )
        if self.orphan_grace_seconds <= self.operation_timeout_seconds:
            raise ValueError("Orphan grace must exceed the operation deadline")
        if (
            max(self.parser_timeout_seconds, self.model_timeout_seconds)
            > self.operation_timeout_seconds
        ):
            raise ValueError(
                "Parser and model timeouts must fit within the operation deadline"
            )
        if (
            self.max_upload_bytes >= self.max_request_bytes
            or self.max_request_bytes > self.max_temp_bytes
        ):
            raise ValueError(
                "Upload must fit within request and temporary storage bounds"
            )
        if self.chunk_overlap_chars >= self.chunk_chars:
            raise ValueError("Chunk overlap must be smaller than chunk size")
        if self.pagination_default_count > self.pagination_max_count:
            raise ValueError("Default pagination exceeds the maximum")
        if self.storage_backend == "s3" and (
            not self.s3_endpoint
            or not self.s3_endpoint.startswith("https://")
            or not all(
                (self.s3_region, self.s3_bucket, self.s3_access_key, self.s3_secret_key)
            )
        ):
            raise ValueError(
                "S3 storage requires HTTPS endpoint, region, bucket and credentials"
            )
        return self

    @property
    def admin_enabled(self) -> bool:
        return (
            self.admin_api_enabled
            and self.app_mode != "demo"
            and bool(self.admin_token)
        )

    @property
    def visitor_workspaces_available(self) -> bool:
        consent_ready = bool(self.current_consent_version and self.consent_notice)
        secrets_ready = bool(
            self.session_secret and self.csrf_secret and self.allowed_origin
        )
        privacy_ready = self.app_mode != "demo" or bool(
            self.gemini_tier == "free" and self.privacy_contact_email
        )
        return (
            self.visitor_workspaces_enabled
            and consent_ready
            and secrets_ready
            and privacy_ready
        )

    @property
    def live_ai_enabled(self) -> bool:
        configured = bool(
            self.gemini_api_key and self.generation_model and self.embedding_model
        )
        return configured and (
            self.app_mode != "demo"
            or bool(self.gemini_tier == "free" and self.privacy_contact_email)
        )


def load_settings(environment: Mapping[str, str] | None = None) -> Settings:
    environment = os.environ if environment is None else environment
    mode = environment.get("APP_MODE", str(DEFAULTS["app_mode"]))
    effective = dict(DEFAULTS)
    if mode == "demo":
        effective.update(DEMO_DEFAULTS)
    for name in DEFAULTS:
        if name.upper() not in environment:
            continue
        value = environment[name.upper()]
        if value.casefold() == "none":
            effective[name] = None
        elif name in {"trusted_proxy_hosts", "ai_blocked_regions"}:
            effective[name] = tuple(
                host.strip() for host in value.split(",") if host.strip()
            )
        else:
            effective[name] = value
    return Settings.model_validate(effective)
