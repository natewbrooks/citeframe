"""Process liveness and database schema readiness."""

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.readiness import schema_is_ready
from app.settings import Settings, load_settings


def create_app(settings: Settings) -> FastAPI:
    application = FastAPI(title="Citeframe", version="0.1.0")
    application.state.settings = settings

    @application.get("/api/v1/health/live")
    def get_liveness() -> dict[str, str]:
        return {"status": "alive"}

    @application.get("/api/v1/health/ready")
    def get_readiness() -> JSONResponse:
        if not settings.database_url:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        try:
            with psycopg.connect(
                settings.database_url.get_secret_value(),
                connect_timeout=settings.database_connect_timeout_seconds,
            ) as connection:
                ready = schema_is_ready(connection)
        except psycopg.Error:
            ready = False
        if not ready:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    return application


app = create_app(load_settings())
