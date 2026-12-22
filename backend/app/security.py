"""Request ID, body bound, no-store headers, text checks and admin guard."""

import logging
import re
import secrets
import uuid
from typing import Any

from fastapi import Request
from starlette.exceptions import HTTPException
from starlette.requests import Request as StarletteRequest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import ApiError, error_response
from app.settings import Settings

logger = logging.getLogger("app")

_UNSAFE_CHARS = re.compile("[\x00\ud800-\udfff]")


def clean_text(value: str) -> str:
    """Drop U+0000 and replace unpaired surrogates, which PostgreSQL rejects."""
    return _UNSAFE_CHARS.sub(lambda m: "" if m.group() == "\x00" else "\ufffd", value)


class SecurityMiddleware:
    """Pure ASGI so bodies are bounded before the framework spools them."""

    def __init__(self, app: ASGIApp, max_request_bytes: int) -> None:
        self.app, self.max_request_bytes = app, max_request_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = message.setdefault("headers", [])
                names = {name for name, _ in headers}
                if b"x-request-id" not in names:
                    headers.append((b"x-request-id", request_id.encode()))
                if b"cache-control" not in names:
                    headers.append((b"cache-control", b"no-store"))
            await send(message)

        seen = 0

        async def bounded_receive() -> Message:
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > self.max_request_bytes:
                raise HTTPException(413, "Request body too large")
            return message

        too_large = ApiError(413, "payload_too_large", "Request body too large")
        declared = dict(scope["headers"]).get(b"content-length", b"")
        try:
            if declared.isdigit() and int(declared) > self.max_request_bytes:
                raise too_large
            await self.app(scope, bounded_receive, send_with_headers)
        except ApiError as error:
            if started:
                raise
            response = error_response(StarletteRequest(scope), error)
            await response(scope, receive, send_with_headers)
        logger.info("request_id=%s %s %s", request_id, scope["method"], scope["path"])


def client_address(request: Request, settings: Settings) -> str:
    """Peer address, or the last untrusted `X-Forwarded-For` hop behind a trusted proxy."""
    peer = request.client.host if request.client else ""
    trusted = settings.trusted_proxy_hosts
    if peer not in trusted:
        return peer
    hops = request.headers.get("x-forwarded-for", "").split(",")
    return next(
        (h for h in map(str.strip, reversed(hops)) if h and h not in trusted), peer
    )


def contains_unsafe_text(value: Any) -> bool:
    """True for U+0000 or unpaired surrogates in any string, key or nested value."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return True
        return "\x00" in value
    if isinstance(value, dict):
        return any(
            contains_unsafe_text(k) or contains_unsafe_text(v) for k, v in value.items()
        )
    if isinstance(value, list):
        return any(contains_unsafe_text(item) for item in value)
    return False


async def reject_unsafe_text(request: Request) -> None:
    """Global dependency: 422 for unsafe text in query, JSON and multipart fields."""
    values: list[Any] = [dict(request.query_params)]
    if "json" in request.headers.get("content-type", ""):
        try:
            values.append(await request.json())
        except ValueError:
            pass
    if "multipart/form-data" in request.headers.get("content-type", ""):
        form = await request.form()
        values.extend(
            value if isinstance(value, str) else value.filename
            for value in form.values()
        )
    if any(contains_unsafe_text(value) for value in values):
        raise ApiError(422, "invalid_text", "Text contains NUL or invalid Unicode")


async def require_admin(request: Request) -> None:
    """Admin only via an explicit `Authorization: Bearer` header, never a fallback."""
    settings = request.app.state.settings
    if not settings.admin_enabled:
        raise ApiError(403, "admin_disabled", "Admin API is disabled")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    expected = settings.admin_token.get_secret_value().encode()
    if scheme.lower() != "bearer" or not secrets.compare_digest(
        token.encode(), expected
    ):
        raise ApiError(
            401,
            "unauthorized",
            "Invalid admin token",
            None,
            {"WWW-Authenticate": "Bearer"},
        )
