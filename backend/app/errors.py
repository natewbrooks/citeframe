"""Error envelope, request IDs and central exception mapping."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("app")
STATUS_CODES = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    422: "invalid_request",
    429: "rate_limited",
    503: "unavailable",
}


class ApiError(Exception):
    """Domain error mapped to `{error: {code, message, request_id, details?}}`."""

    def __init__(self, status_code, code, message, details=None, headers=None):
        self.status_code, self.code, self.message = status_code, code, message
        self.details, self.headers = details, headers


def error_response(request: Request, error: ApiError) -> JSONResponse:
    request_id = request.scope.get("state", {}).get("request_id")
    body = {"code": error.code, "message": error.message, "request_id": request_id}
    if error.details is not None:
        body["details"] = error.details
    headers = {
        **(error.headers or {}),
        "X-Request-ID": str(request_id),
        "Cache-Control": "no-store",
    }
    return JSONResponse({"error": body}, error.status_code, headers)


def install_error_handlers(application: FastAPI) -> None:
    @application.exception_handler(ApiError)
    async def handle_api_error(request: Request, error: ApiError):
        return error_response(request, error)

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, error: StarletteHTTPException):
        code = STATUS_CODES.get(error.status_code, "error")
        message = str(error.detail)
        return error_response(
            request, ApiError(error.status_code, code, message, None, error.headers)
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, error: RequestValidationError):
        details = [
            {"field": ".".join(map(str, item["loc"])), "message": item["msg"]}
            for item in error.errors()
        ]
        return error_response(
            request, ApiError(422, "invalid_request", "Invalid request", details)
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, error: Exception):
        request_id = request.scope.get("state", {}).get("request_id")
        logger.error("unhandled error request_id=%s", request_id, exc_info=error)
        return error_response(
            request, ApiError(500, "internal_error", "Internal server error")
        )
