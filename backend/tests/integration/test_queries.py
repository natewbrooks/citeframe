"""Curated read routes against the seeded fixtures on real PostgreSQL."""

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from app.main import create_app
from app.models import AssetNetwork
from app.seed import seed_curated
from app.settings import load_settings
from app.storage import LocalObjectStore
from fastapi.testclient import TestClient
from tests.database import wipe_curated

API = "/api/v1"


@pytest.fixture(scope="module")
def client(database_url, migrated_database, tmp_path_factory):
    path = tmp_path_factory.mktemp("originals")
    settings = load_settings(
        {
            "DATABASE_URL": database_url,
            "LOCAL_STORAGE_PATH": str(path),
            "PUBLIC_CURATED_ENABLED": "true",
            "DEMO_FIXTURES_ENABLED": "true",
        }
    )
    wipe_curated(migrated_database)
    store = LocalObjectStore(path)
    seed_curated(migrated_database, store, settings, Path(settings.fixtures_path))
    application = create_app(settings)
    application.state.store = store
    yield TestClient(application, raise_server_exceptions=False)
    wipe_curated(migrated_database)


def items(client, path):
    response = client.get(f"{API}{path}")
    assert response.status_code == 200
    return response.json()


def test_seeded_counts_and_effective_date(client):
    assert items(client, "/assets")["total"] == 4
    findings = items(client, "/findings")
    assert findings["total"] == 4 and findings["as_of"] == "2026-12-22"
    assert client.get(f"{API}/capabilities").json()["effective_as_of"] == "2026-12-22"
    overview = items(client, "/overview")
    assert overview["total_assets"] == 4 and overview["open_findings"] == 4
    assert overview["open_critical"] == 2 and overview["overdue_findings"] == 2
    assert overview["open_unknown_policy"] == 0
    assert overview["severity_distribution"] == {
        "critical": 2,
        "high": 1,
        "medium": 1,
        "low": 0,
    }


def test_overdue_filters_and_order(client):
    late = items(client, "/findings?overdue=true")["items"]
    assert [(f["finding_code"], f["days_overdue"]) for f in late] == [
        ("F-001", 10),
        ("F-003", 7),
    ]
    prod = items(
        client, "/findings?severity=critical&environment=production&overdue=true"
    )
    assert [f["asset"]["hostname"] for f in prod["items"]] == ["WEB-01"]
    ontime = items(client, "/findings?overdue=false")["items"]
    assert [f["finding_code"] for f in ontime] == ["F-002", "F-004"]
    everything = items(client, "/findings?status=all")["items"]
    resolved = everything[-1]
    assert resolved["finding_code"] == "F-005" and resolved["overdue"] is False
    assert resolved["days_overdue"] is None and resolved["due_on"] == "2027-01-30"
    page = items(client, "/findings?status=all&limit=2&offset=2")
    assert page["total"] == 5 and len(page["items"]) == 2


def test_as_of_changes_results(client):
    late = items(client, "/findings?as_of=2026-12-26&overdue=true")["items"]
    assert [f["finding_code"] for f in late] == ["F-001", "F-002", "F-003"]
    assert items(client, "/findings?as_of=2026-12-10")["total"] == 2


@pytest.mark.parametrize(
    "path",
    [
        "/findings?severity=urgent",
        "/findings?environment=prod",
        "/findings?overdue=maybe",
        "/findings?status=closed",
        "/findings?as_of=2026-13-01",
        "/findings?as_of=2101-01-01",
        "/findings?limit=0",
        "/findings?limit=101",
        "/findings?offset=-1",
        "/assets?environment=prod",
        "/overview?as_of=1899-12-31",
    ],
)
def test_bad_filters_are_rejected(client, path):
    response = client.get(f"{API}{path}")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_evidence_unknown_is_404(client):
    assert client.get(f"{API}/evidence/{uuid.uuid4()}").status_code == 404


def test_sources_and_missing_network(client, migrated_database):
    finding = items(client, "/findings?asset=web-01&severity=critical")["items"][0]
    assert finding["network"] == {"segment": "dmz", "externally_accessible": True}
    for name, fragment in finding["sources"].items():
        evidence = items(client, f"/evidence/{fragment}")
        assert evidence["document"]["filename"]
        assert evidence["content"] and evidence["locator"], name
    with migrated_database.begin() as connection:
        connection.execute(sa.delete(AssetNetwork))
    assert items(client, "/findings")["items"][0]["network"] is None
    assert all(a["network"] is None for a in items(client, "/assets")["items"])
