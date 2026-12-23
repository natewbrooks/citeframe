"""Response models for the routes the frontend consumes. Others return plain JSON."""

from typing import Literal

from pydantic import BaseModel


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str | None
    details: list[dict[str, str]] | None = None


class ErrorBody(BaseModel):
    error: ErrorDetail


class Capabilities(BaseModel):
    deployment_mode: Literal["self_hosted", "demo"]
    is_demo: bool
    visitor_workspaces_enabled: bool
    live_ai_enabled: bool
    effective_as_of: str
    public_curated_enabled: bool
    admin_api_enabled: bool
    current_consent_version: str | None
    consent_notice: str | None
    privacy_contact_email: str | None
    max_upload_bytes: int | None
    max_pdf_pages: int | None
    max_documents_per_user: int | None
    document_retention_hours: int | None
    daily_uploads_per_user: int | None
    daily_ai_jobs_per_user: int | None
    daily_uploads_global: int | None
    daily_ai_jobs_global: int | None
    max_chat_sessions: int | None
    max_turns_per_session: int | None
    session_ttl_hours: int | None
    cleanup_interval_minutes: int | None


class SessionBody(BaseModel):
    authenticated: bool
    expires_at: str | None
    csrf_token: str | None


class Quota(BaseModel):
    used: int
    limit: int | None
    daily_uploads_remaining: int | None
    daily_ai_jobs_remaining: int | None
    resets_in_seconds: int | None
    live_ai_enabled: bool


class OwnedDocument(BaseModel):
    """Expired or deleting files carry only `id`, `status` and `can_delete`."""

    id: str
    status: str
    can_delete: bool
    filename: str | None = None
    document_kind: str | None = None
    media_type: str | None = None
    size_bytes: int | None = None
    created_at: str | None = None
    expires_at: str | None = None
    index_status: str | None = None
    consent_current: bool | None = None
    is_listed: bool | None = None


class OwnedDocumentList(BaseModel):
    items: list[OwnedDocument]
    total: int


class CuratedDocument(BaseModel):
    """Admin readers also get the state fields."""

    id: str
    filename: str
    document_kind: str
    media_type: str
    size_bytes: int
    status: str
    created_at: str
    is_listed: bool
    object_state: str | None = None
    index_status: str | None = None
    error_code: str | None = None
    error_detail: str | None = None
    can_retry: bool | None = None


class CuratedDocumentList(BaseModel):
    items: list[CuratedDocument]
    total: int


class Fragment(BaseModel):
    id: str
    ordinal: int
    kind: str
    locator: str
    content: str


class FragmentList(BaseModel):
    items: list[Fragment]
    total: int


class FindingAsset(BaseModel):
    id: str
    hostname: str
    environment: str


class Network(BaseModel):
    segment: str
    externally_accessible: bool


class FindingSources(BaseModel):
    finding: str
    asset: str
    network: str | None
    policy: str | None


class Finding(BaseModel):
    id: str
    finding_code: str
    title: str
    severity: str
    status: str
    discovered_on: str
    asset: FindingAsset
    network: Network | None
    policy_days: int | None
    due_on: str | None
    days_overdue: int | None
    overdue: bool | None
    sources: FindingSources


class FindingList(BaseModel):
    items: list[Finding]
    total: int
    as_of: str


class EvidenceDocument(BaseModel):
    id: str
    filename: str
    document_kind: str


class Evidence(BaseModel):
    id: str
    kind: str
    locator: str
    content: str
    document: EvidenceDocument


class ChatSession(BaseModel):
    id: str
    title: str
    created_at: str


class ChatSessionList(BaseModel):
    items: list[ChatSession]
    total: int


class Fact(BaseModel):
    """A computed finding or asset row. Fields beyond `type` and `sources` vary."""

    type: Literal["finding", "asset"]
    hostname: str
    environment: str | None = None
    owner: str | None = None
    os: str | None = None
    finding_code: str | None = None
    title: str | None = None
    severity: str | None = None
    due_on: str | None = None
    days_overdue: int | None = None
    overdue: bool | None = None
    sources: dict[str, str]


class ChatMessage(BaseModel):
    id: str
    sequence: int
    role: Literal["user", "assistant"]
    content: str
    created_at: str
    citations: list[str]
    facts: list[Fact]


class ChatMessageList(BaseModel):
    items: list[ChatMessage]
    last_sequence: int


class ChatTurn(BaseModel):
    message: ChatMessage
    last_sequence: int


class RecordedExample(BaseModel):
    label: str
    text: str


class DemoFixture(BaseModel):
    path: str
    sha256: str


class DemoFact(BaseModel):
    finding_code: str
    title: str
    severity: str
    hostname: str
    due_on: str | None
    days_overdue: int | None
    source: str
    locator: str | None


class DemoExample(BaseModel):
    id: str
    question: str
    filters: dict[str, str | bool | int]
    as_of: str
    fixture: DemoFixture
    facts: list[DemoFact]
    recorded_example: RecordedExample


class DemoExampleList(BaseModel):
    items: list[DemoExample]
    total: int
