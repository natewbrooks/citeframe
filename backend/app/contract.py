"""Exports the OpenAPI schema and a route manifest. `--check` fails on drift."""

import json
import sys
from pathlib import Path

from fastapi.routing import APIRoute

from app import chat as chat_routes
from app import demo, documents, indexing, personal, queries, sessions
from app.main import app
from app.security import require_admin

DOCS = Path(__file__).parents[2] / "docs"
ROUTERS = (
    documents.router,
    queries.router,
    demo.router,
    indexing.router,
    sessions.router,
    personal.router,
    chat_routes.router,
)


def _calls(dependant) -> set:
    found = {dependant.call}
    for child in dependant.dependencies:
        found |= _calls(child)
    return found


def _entry(route: APIRoute, router) -> dict:
    calls = _calls(route.dependant) | {d.dependency for d in router.dependencies}
    calls |= {d.dependency for d in route.dependencies}
    names = {c.__name__ for c in calls if c}
    if require_admin in calls:
        access = "admin"
    elif "curated_reader" in names:
        access = "public_curated"
    elif "require_visitor" in names:
        access = "visitor"
    else:
        access = "public"
    protection = (
        "csrf"
        if "require_csrf" in names
        else "origin"
        if "require_origin" in names
        else None
    )
    return {
        "method": sorted(route.methods)[0],
        "path": route.path,
        "access": access,
        "protection": protection,
    }


def _dump(data) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def build() -> dict[str, str]:
    """File name to deterministic JSON text."""
    entries = [
        _entry(route, router)
        for router in ROUTERS
        for route in router.routes
        if isinstance(route, APIRoute)
    ]
    entries += [
        _entry(route, app.router)
        for route in app.router.routes
        if isinstance(route, APIRoute)
    ]
    entries.sort(key=lambda e: (e["path"], e["method"]))
    return {
        "openapi.json": _dump(app.openapi()),
        "api-routes.json": _dump(entries),
    }


if __name__ == "__main__":
    stale = []
    for name, text in build().items():
        path = DOCS / name
        if "--check" not in sys.argv:
            path.write_text(text)
        elif not path.exists() or path.read_text() != text:
            stale.append(name)
    if stale:
        sys.exit(
            f"Stale API contract files: {', '.join(stale)}. Run make api-contract."
        )
