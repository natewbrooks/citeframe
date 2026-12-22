"""Anonymous visitor sessions: hashed cookie token, sliding expiry, Origin and CSRF."""

import datetime
import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from app.cleanup import purge_due_documents
from app.constants import CSRF_HEADER_NAME, SESSION_COOKIE_NAME
from app.documents import get_engine, get_store
from app.errors import ApiError
from app.models import AuthSession, Document, User, Workspace
from app.region import region_blocked
from app.schemas import SessionBody
from app.security import client_address
from app.settings import Settings
from app.storage import ObjectStore


@dataclass(frozen=True)
class Visitor:
    user_id: UUID
    workspace_id: UUID
    expires_at: datetime.datetime
    token: str


class SessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent_version: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(settings: Settings, token: str) -> str:
    key = settings.csrf_secret.get_secret_value().encode()
    return hmac.new(key, token.encode(), "sha256").hexdigest()


def require_enabled(request: Request) -> None:
    if not request.app.state.settings.visitor_workspaces_available:
        raise ApiError(404, "not_found", "Visitor workspaces are disabled")


def require_origin(request: Request) -> None:
    """Exact match with the configured origin. Missing or different is refused."""
    expected = request.app.state.settings.allowed_origin
    if request.headers.get("origin") != expected:
        raise ApiError(403, "bad_origin", "Origin not allowed")


def set_cookie(response: Response, token: str, expires_at: datetime.datetime) -> None:
    seconds = (expires_at - datetime.datetime.now(datetime.UTC)).total_seconds()
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=max(1, int(seconds)),
        httponly=True,
        secure=True,
        samesite="lax",
    )


def get_visitor(
    request: Request, response: Response, engine: Engine = Depends(get_engine)
) -> Visitor | None:
    """The cookie's visitor, with expiry slid forward, else None.

    Expiry is never earlier than the visitor's last file expiry.
    """
    settings = request.app.state.settings
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token or not settings.visitor_workspaces_available:
        return None
    last_file_expiry = (
        sa.select(sa.func.max(Document.expires_at))
        .select_from(Document)
        .join(Workspace, Workspace.id == Document.workspace_id)
        .where(Workspace.owner_user_id == AuthSession.user_id)
        .scalar_subquery()
    )
    ttl = datetime.timedelta(hours=settings.session_ttl_hours)
    with engine.begin() as connection:
        slid = connection.execute(
            sa.update(AuthSession)
            .where(
                AuthSession.token_hash == hash_token(token),
                AuthSession.expires_at > sa.func.now(),
            )
            .values(expires_at=sa.func.greatest(sa.func.now() + ttl, last_file_expiry))
            .returning(AuthSession.user_id, AuthSession.expires_at)
        ).first()
        if not slid:
            return None
        workspace_id = connection.execute(
            sa.select(Workspace.id).where(Workspace.owner_user_id == slid.user_id)
        ).scalar_one()
    set_cookie(response, token, slid.expires_at)
    return Visitor(slid.user_id, workspace_id, slid.expires_at, token)


def require_visitor(visitor: Visitor | None = Depends(get_visitor)) -> Visitor:
    if visitor is None:
        raise ApiError(401, "unauthorized", "No active session")
    return visitor


def require_csrf(
    request: Request,
    _origin: None = Depends(require_origin),
    visitor: Visitor = Depends(require_visitor),
) -> Visitor:
    """Gate for every cookie-authenticated change: exact Origin plus CSRF header."""
    expected = csrf_token(request.app.state.settings, visitor.token)
    supplied = request.headers.get(CSRF_HEADER_NAME, "")
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise ApiError(403, "bad_csrf", "Invalid CSRF token")
    return visitor


def session_body(
    settings: Settings, token: str | None, expires_at: datetime.datetime | None
) -> dict:
    return {
        "authenticated": token is not None,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "csrf_token": csrf_token(settings, token) if token else None,
    }


router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_enabled)])


@router.get("/session", response_model=SessionBody)
def read_session(
    request: Request,
    visitor: Visitor | None = Depends(get_visitor),
    engine: Engine = Depends(get_engine),
    store: ObjectStore = Depends(get_store),
):
    settings = request.app.state.settings
    if visitor:
        try:
            purge_due_documents(engine, store, settings, visitor.workspace_id)
        except Exception:
            logging.getLogger("app").exception("returning visitor cleanup failed")
    token, expires_at = (visitor.token, visitor.expires_at) if visitor else (None, None)
    return session_body(settings, token, expires_at)


@router.post(
    "/session", dependencies=[Depends(require_origin)], response_model=SessionBody
)
def create_session(
    body: SessionRequest,
    request: Request,
    response: Response,
    visitor: Visitor | None = Depends(get_visitor),
    engine: Engine = Depends(get_engine),
) -> dict:
    settings = request.app.state.settings
    if body.consent_version != settings.current_consent_version:
        raise ApiError(409, "consent_outdated", "Consent version is outdated")
    if visitor:
        return session_body(settings, visitor.token, visitor.expires_at)
    address = client_address(request, settings)
    if region_blocked(settings, address):
        raise ApiError(
            403, "region_unavailable", "Not available in your region on the free tier"
        )
    wait = request.app.state.session_limiter.hit(address)
    if wait is not None:
        raise ApiError(
            429, "rate_limited", "Too many sessions", None, {"Retry-After": str(wait)}
        )
    token = secrets.token_urlsafe(32)
    ttl = datetime.timedelta(hours=settings.session_ttl_hours)
    with engine.begin() as connection:
        user_id = connection.execute(sa.insert(User).returning(User.id)).scalar_one()
        connection.execute(
            sa.insert(Workspace).values(owner_user_id=user_id, kind="personal")
        )
        expires_at = connection.execute(
            sa.insert(AuthSession)
            .values(
                user_id=user_id,
                token_hash=hash_token(token),
                expires_at=sa.func.now() + ttl,
            )
            .returning(AuthSession.expires_at)
        ).scalar_one()
    set_cookie(response, token, expires_at)
    response.status_code = 201
    return session_body(settings, token, expires_at)
