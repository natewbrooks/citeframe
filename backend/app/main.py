"""Process liveness, database readiness and public capabilities."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.chat import router as chat_router
from app.cleanup import cleanup_loop
from app.constants import RATE_LIMIT_WINDOW_SECONDS
from app.demo import router as demo_router
from app.documents import get_engine
from app.documents import router as documents_router
from app.errors import install_error_handlers
from app.indexing import router as indexing_router
from app.personal import router as personal_router
from app.policies.deployment_policy import effective_limits
from app.queries import effective_as_of
from app.queries import router as queries_router
from app.ratelimit import RateLimiter
from app.readiness import schema_is_ready
from app.schemas import Capabilities, ErrorBody
from app.security import SecurityMiddleware, reject_unsafe_text
from app.seed import verify_fixtures
from app.sessions import router as sessions_router
from app.settings import Settings, load_settings


class SinglePageFiles(StaticFiles):
    """Built frontend. Unknown paths get `index.html`, but never under `/api`."""

    async def get_response(self, path, scope):
        if path.startswith("api/") or path == "api":
            raise HTTPException(404)
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            return await super().get_response("index.html", scope)


ERROR_RESPONSES = {"default": {"model": ErrorBody}}


@asynccontextmanager
async def lifespan(application: FastAPI):
    task = (
        asyncio.create_task(cleanup_loop(application))
        if application.state.settings.visitor_workspaces_available
        else None
    )
    yield
    if task:
        task.cancel()


def create_app(settings: Settings) -> FastAPI:
    application = FastAPI(
        title="Citeframe",
        version="0.1.0",
        dependencies=[Depends(reject_unsafe_text)],
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.add_middleware(
        SecurityMiddleware, max_request_bytes=settings.max_request_bytes
    )
    application.state.session_limiter = RateLimiter(
        settings.per_client_hourly_sessions, RATE_LIMIT_WINDOW_SECONDS
    )
    application.state.upload_limiter = RateLimiter(
        settings.per_client_hourly_uploads, RATE_LIMIT_WINDOW_SECONDS
    )
    application.state.ai_limiter = RateLimiter(
        settings.per_client_hourly_ai_jobs, RATE_LIMIT_WINDOW_SECONDS
    )
    install_error_handlers(application)
    for router in (
        documents_router,
        queries_router,
        demo_router,
        indexing_router,
        sessions_router,
        personal_router,
        chat_router,
    ):
        application.include_router(router, responses=ERROR_RESPONSES)

    @application.get("/api/v1/health/live")
    def get_liveness() -> dict[str, str]:
        return {"status": "alive"}

    @application.get("/api/v1/health/ready")
    def get_readiness(request: Request) -> JSONResponse:
        if not settings.database_url:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        try:
            with psycopg.connect(
                settings.database_url.get_secret_value(),
                connect_timeout=settings.database_connect_timeout_seconds,
            ) as connection:
                ready = schema_is_ready(connection)
            if ready and settings.demo_fixtures_enabled:
                ready = not verify_fixtures(get_engine(request), settings)
        except (psycopg.Error, SQLAlchemyError):
            ready = False
        if not ready:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @application.get("/api/v1/capabilities", response_model=Capabilities)
    def get_capabilities() -> dict[str, object]:
        return {
            "deployment_mode": settings.app_mode,
            "is_demo": settings.app_mode == "demo",
            "visitor_workspaces_enabled": settings.visitor_workspaces_available,
            "live_ai_enabled": settings.live_ai_enabled,
            "effective_as_of": effective_as_of(settings).isoformat(),
            "public_curated_enabled": settings.public_curated_enabled,
            "admin_api_enabled": settings.admin_enabled,
            "current_consent_version": settings.current_consent_version,
            "consent_notice": settings.consent_notice,
            "privacy_contact_email": settings.privacy_contact_email,
            **effective_limits(settings),
        }

    if settings.static_path:
        application.mount("/", SinglePageFiles(directory=Path(settings.static_path)))
    return application


app = create_app(load_settings())
