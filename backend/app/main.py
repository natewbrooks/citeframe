"""Process liveness and initial database connectivity readiness."""

import os

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(title="Citeframe", version="0.1.0")


@app.get("/api/v1/health/live")
def get_liveness() -> dict[str, str]:
    return {"status": "alive"}


@app.get("/api/v1/health/ready")
def get_readiness() -> JSONResponse:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    try:
        with psycopg.connect(database_url, connect_timeout=3) as connection:
            connection.execute("SELECT 1")
    except psycopg.Error:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ready"})
