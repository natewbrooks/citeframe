"""Recorded demo examples: computed facts, pinned fixtures, no provider calls."""

from pathlib import Path

import pytest
from app import demo
from app.main import create_app
from app.seed import seed_curated
from app.settings import load_settings
from app.storage import LocalObjectStore
from fastapi.testclient import TestClient
from tests.database import wipe_curated

URL = "/api/v1/demo/examples"


@pytest.fixture
def make(database_url, migrated_database, tmp_path):
    wipe_curated(migrated_database)

    def build(seeded=True, **extra):
        settings = load_settings(
            {
                "DATABASE_URL": database_url,
                "LOCAL_STORAGE_PATH": str(tmp_path),
                "PUBLIC_CURATED_ENABLED": "true",
                "DEMO_FIXTURES_ENABLED": "true",
                **extra,
            }
        )
        if seeded:
            store = LocalObjectStore(tmp_path)
            seed_curated(
                migrated_database, store, settings, Path(settings.fixtures_path)
            )
        return TestClient(create_app(settings), raise_server_exceptions=False)

    yield build
    wipe_curated(migrated_database)


def test_visitor_gets_cited_examples_without_a_provider(make):
    reply = make().get(URL)
    assert reply.status_code == 200
    body = reply.json()
    assert [e["id"] for e in body["items"]] == [
        "overdue-critical-production",
        "overdue-open",
    ]
    first = body["items"][0]
    assert (
        first["as_of"] == "2026-12-22" and first["fixture"]["path"] == "findings.json"
    )
    assert [f["finding_code"] for f in first["facts"]] == ["F-001"]
    assert first["facts"][0]["days_overdue"] == 10 and first["facts"][0]["locator"]
    assert first["recorded_example"]["label"].startswith("Recorded example")


def test_missing_fixture_or_disabled_profile_returns_none(make):
    assert make(seeded=False).get(URL).json() == {"items": [], "total": 0}
    off = make(DEMO_FIXTURES_ENABLED="false")
    assert off.get(URL).json() == {"items": [], "total": 0}


def test_changed_fixture_drops_stale_examples(make, monkeypatch):
    client = make()
    changed = tuple(
        {**e, "sha256": "0" * 64} if e["id"] == "overdue-open" else e
        for e in demo.DEMO_EXAMPLES
    )
    monkeypatch.setattr(demo, "DEMO_EXAMPLES", changed)
    assert [e["id"] for e in client.get(URL).json()["items"]] == [
        "overdue-critical-production"
    ]
    wrong_rows = tuple({**e, "finding_codes": ("F-009",)} for e in demo.DEMO_EXAMPLES)
    monkeypatch.setattr(demo, "DEMO_EXAMPLES", wrong_rows)
    assert client.get(URL).json()["total"] == 0


def test_private_when_curated_is_not_public(make):
    assert make(PUBLIC_CURATED_ENABLED="false").get(URL).status_code in (401, 403)
