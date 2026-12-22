"""Profile overlays and unsafe configuration rejection without global mutation."""

import pytest
from app.constants import DEFAULTS, DEMO_DEFAULTS, VECTOR_DIMENSIONS
from app.settings import Settings, load_settings
from pydantic import ValidationError


def test_self_hosted_defaults_are_uncapped_and_credential_disabled():
    settings = load_settings({})
    assert settings.app_mode == "self_hosted"
    assert settings.max_documents_per_user is None
    assert settings.document_retention_hours is None
    assert settings.daily_ai_jobs_global is None
    assert not settings.admin_enabled
    assert not settings.live_ai_enabled
    assert not settings.visitor_workspaces_available
    assert set(Settings.model_fields) == set(DEFAULTS)
    assert VECTOR_DIMENSIONS == 768
    with pytest.raises(TypeError):
        DEFAULTS["max_documents_per_user"] = 2
    with pytest.raises(TypeError):
        DEMO_DEFAULTS["max_documents_per_user"] = 3


def test_demo_overlay_is_not_erased_by_missing_environment():
    settings = load_settings({"APP_MODE": "demo"})
    assert settings.max_documents_per_user == 2
    assert settings.document_retention_hours == 6
    assert settings.daily_ai_jobs_global == 100
    assert settings.public_curated_enabled
    assert settings.demo_fixtures_enabled
    assert not settings.live_ai_enabled
    assert not settings.visitor_workspaces_available
    assert type(settings) is type(load_settings({}))


def test_custom_optional_limits_and_none_sentinel():
    settings = load_settings({"APP_MODE": "demo", "MAX_DOCUMENTS_PER_USER": "3"})
    assert settings.max_documents_per_user == 3
    settings = load_settings(
        {"MAX_DOCUMENTS_PER_USER": "3", "DOCUMENT_RETENTION_HOURS": "NoNe"}
    )
    assert settings.max_documents_per_user == 3
    assert settings.document_retention_hours is None
    assert load_settings({"DAILY_AI_JOBS_GLOBAL": "20"}).daily_ai_jobs_global == 20


@pytest.mark.parametrize(
    "environment",
    [
        {"APP_MODE": "browser"},
        {"MAX_UPLOAD_BYTES": "0"},
        {"DOCUMENT_RETENTION_HOURS": "-1"},
        {"MAX_DOCUMENTS_PER_USER": ""},
        {"APP_MODE": "demo", "MAX_DOCUMENTS_PER_USER": "none"},
        {"APP_MODE": "demo", "DAILY_AI_JOBS_GLOBAL": "none"},
        {"APP_MODE": "demo", "ADMIN_API_ENABLED": "true", "ADMIN_TOKEN": "test-secret"},
        {"APP_MODE": "demo", "GEMINI_TIER": "paid"},
        {"APP_MODE": "demo", "AI_BLOCKED_REGIONS": "none"},
        {"ADMIN_API_ENABLED": "true"},
        {"MAX_CONTEXT_TOKENS": "1000000"},
        {"ORPHAN_GRACE_SECONDS": "300"},
        {"MODEL_TIMEOUT_SECONDS": "301"},
        {"CHUNK_OVERLAP_CHARS": "1200"},
        {"PAGINATION_DEFAULT_COUNT": "101"},
        {"STORAGE_BACKEND": "s3", "S3_ENDPOINT": "http://unsafe.invalid"},
        {"CLEANUP_INTERVAL_MINUTES": "none"},
    ],
)
def test_unsafe_settings_fail_at_startup(environment):
    with pytest.raises(ValidationError):
        load_settings(environment)


def test_secrets_are_redacted_and_admin_requires_explicit_configuration():
    settings = load_settings(
        {"ADMIN_API_ENABLED": "true", "ADMIN_TOKEN": "secret-value"}
    )
    assert settings.admin_enabled
    assert "secret-value" not in repr(settings)
    assert "secret-value" not in settings.model_dump_json()
    with pytest.raises(ValidationError) as failure:
        load_settings({"APP_MODE": "invalid", "GEMINI_API_KEY": "private-value"})
    assert "private-value" not in str(failure.value)


def test_ai_and_visitor_readiness_require_separate_explicit_configuration():
    environment = {
        "APP_MODE": "demo",
        "GEMINI_API_KEY": "test-key",
        "GENERATION_MODEL": "test-generation",
        "EMBEDDING_MODEL": "test-embedding",
    }
    assert not load_settings(environment).live_ai_enabled
    environment.update(
        {"GEMINI_TIER": "free", "PRIVACY_CONTACT_EMAIL": "demo@example.invalid"}
    )
    assert load_settings(environment).live_ai_enabled
    assert not load_settings(environment).visitor_workspaces_available
    environment.update(
        {
            "CURRENT_CONSENT_VERSION": "test-v1",
            "CONSENT_NOTICE": "Test only",
            "SESSION_SECRET": "test-session-secret",
            "CSRF_SECRET": "test-csrf-secret",
            "ALLOWED_ORIGIN": "https://example.invalid",
        }
    )
    assert load_settings(environment).visitor_workspaces_available
