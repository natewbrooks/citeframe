"""Seed verification, readiness gate, reset and operator commands on PostgreSQL."""

import json
import uuid

import pytest
import sqlalchemy as sa
from app.main import create_app
from app.models import Document, SourceFragment
from app.operator import main
from app.seed import reset_curated, seed_curated, verify_fixtures
from app.settings import load_settings
from app.storage import LocalObjectStore
from fastapi.testclient import TestClient
from tests.samples import inventory, write_fixtures


@pytest.fixture(autouse=True)
def _clean(clean_curated):
    pass


@pytest.fixture
def env(database_url, migrated_database, tmp_path):
    fixtures = tmp_path / "fixtures"
    write_fixtures(fixtures)
    settings = load_settings(
        {
            "DATABASE_URL": database_url,
            "FIXTURES_PATH": str(fixtures),
            "LOCAL_STORAGE_PATH": str(tmp_path / "originals"),
            "DEMO_FIXTURES_ENABLED": "true",
        }
    )
    return settings, LocalObjectStore(tmp_path / "originals"), fixtures


def ready(settings, store):
    application = create_app(settings)
    application.state.store = store
    return TestClient(application).get("/api/v1/health/ready").status_code


def test_seed_verifies_and_gates_readiness(migrated_database, env):
    settings, store, fixtures = env
    assert ready(settings, store) == 503
    assert "inventory.xlsx is not seeded" in verify_fixtures(
        migrated_database, settings
    )
    seed_curated(migrated_database, store, settings, fixtures)
    assert verify_fixtures(migrated_database, settings, store) == []
    assert ready(settings, store) == 200
    with migrated_database.connect() as connection:
        listed = connection.execute(
            sa.select(Document.filename).where(Document.is_listed)
        ).scalars()
    assert sorted(listed) == ["findings.json", "inventory.xlsx"]


def test_self_hosted_is_ready_with_empty_curated(migrated_database, env):
    settings, store, _ = env
    plain = load_settings({"DATABASE_URL": settings.database_url.get_secret_value()})
    assert ready(plain, store) == 200


def test_verify_reports_each_failure(migrated_database, env):
    settings, store, fixtures = env
    seed_curated(migrated_database, store, settings, fixtures)
    with migrated_database.connect() as connection:
        doc = connection.execute(
            sa.select(Document).where(Document.document_kind == "inventory_xlsx")
        ).one()
    store.put(doc.storage_key, b"tampered")
    assert verify_fixtures(migrated_database, settings, store) == [
        "inventory.xlsx original is corrupt"
    ]
    store.delete(doc.storage_key)
    assert verify_fixtures(migrated_database, settings, store) == [
        "inventory.xlsx original is unavailable"
    ]
    with migrated_database.begin() as connection:
        connection.execute(
            sa.text("UPDATE source_fragments SET locator = 'x' WHERE document_id = :d"),
            {"d": doc.id},
        )
        connection.execute(
            sa.text("UPDATE documents SET status='failed' WHERE id = :d"), {"d": doc.id}
        )
    assert verify_fixtures(migrated_database, settings) == ["inventory.xlsx is failed"]
    assert ready(settings, store) == 503


def test_extra_document_and_count_mismatch(migrated_database, env):
    settings, store, fixtures = env
    seed_curated(migrated_database, store, settings, fixtures)
    import io

    from app.ingestion import upload_document
    from app.persistence import import_document

    with migrated_database.connect() as connection:
        workspace = connection.execute(
            sa.text("SELECT id FROM workspaces WHERE kind='curated'")
        ).scalar_one()
    extra = upload_document(
        migrated_database,
        store,
        settings,
        workspace,
        "inventory_xlsx",
        "x",
        io.BytesIO(inventory("EXTRA-01")),
    )
    import_document(migrated_database, store, settings, extra.document_id)
    problems = verify_fixtures(migrated_database, settings)
    assert f"unexpected curated document {extra.document_id}" in problems
    assert "assets is 2, expected 1" in problems


def cite_sample(engine):
    """A visitor chat that cites a sample, and one that does not."""
    ids = {name: uuid.uuid4() for name in ("user", "ws", "cited", "plain")}
    with engine.begin() as connection:
        fragment = connection.execute(
            sa.select(SourceFragment.id, SourceFragment.workspace_id).limit(1)
        ).one()
        connection.execute(
            sa.text("INSERT INTO users (id) VALUES (:u)"), {"u": ids["user"]}
        )
        connection.execute(
            sa.text(
                "INSERT INTO workspaces (id, kind, owner_user_id) VALUES (:w, 'personal', :u)"
            ),
            {"w": ids["ws"], "u": ids["user"]},
        )
        for name in ("cited", "plain"):
            connection.execute(
                sa.text(
                    "INSERT INTO chat_sessions (id, workspace_id, workspace_kind, title) "
                    "VALUES (:s, :w, 'personal', 't')"
                ),
                {"s": ids[name], "w": ids["ws"]},
            )
            for sequence, role in ((1, "user"), (2, "assistant")):
                message = uuid.uuid4()
                connection.execute(
                    sa.text(
                        "INSERT INTO messages (id, workspace_id, session_id, sequence, role, content) "
                        "VALUES (:m, :w, :s, :n, :r, 'c')"
                    ),
                    {
                        "m": message,
                        "w": ids["ws"],
                        "s": ids[name],
                        "n": sequence,
                        "r": role,
                    },
                )
                if name == "cited" and role == "assistant":
                    connection.execute(
                        sa.text(
                            "INSERT INTO message_evidence (message_id, fragment_id, workspace_id, "
                            "fragment_workspace_id, fragment_workspace_kind, citation_order) "
                            "VALUES (:m, :f, :w, :fw, 'curated', 1)"
                        ),
                        {
                            "m": message,
                            "f": fragment.id,
                            "w": ids["ws"],
                            "fw": fragment.workspace_id,
                        },
                    )
    return ids


def test_reset_needs_confirmation_and_removes_citing_chats(migrated_database, env):
    settings, store, fixtures = env
    seed_curated(migrated_database, store, settings, fixtures)
    ids = cite_sample(migrated_database)
    try:
        with migrated_database.connect() as connection:
            keys = connection.execute(sa.select(Document.storage_key)).scalars().all()
        with pytest.raises(ValueError):
            reset_curated(migrated_database, store, settings, False)
        assert reset_curated(migrated_database, store, settings, True) == 4
        with migrated_database.connect() as connection:
            assert (
                connection.execute(
                    sa.select(sa.func.count()).select_from(Document)
                ).scalar_one()
                == 0
            )
            chats = (
                connection.execute(sa.text("SELECT id FROM chat_sessions"))
                .scalars()
                .all()
            )
        assert chats == [ids["plain"]]
        assert all(store.head(key) is None for key in keys)
        seed_curated(migrated_database, store, settings, fixtures)
        assert verify_fixtures(migrated_database, settings, store) == []
    finally:
        with migrated_database.begin() as connection:
            connection.execute(sa.text("DELETE FROM chat_sessions"))
            connection.execute(
                sa.text("DELETE FROM workspaces WHERE id = :w"), {"w": ids["ws"]}
            )
            connection.execute(
                sa.text("DELETE FROM users WHERE id = :u"), {"u": ids["user"]}
            )


def test_operator_commands(migrated_database, env, monkeypatch, capsys):
    settings, store, fixtures = env
    monkeypatch.setenv("DATABASE_URL", settings.database_url.get_secret_value())
    monkeypatch.setenv("FIXTURES_PATH", str(fixtures))
    monkeypatch.setenv("LOCAL_STORAGE_PATH", settings.local_storage_path)
    assert main(["verify"]) == 1
    assert main(["seed"]) == 0
    assert main(["seed"]) == 0
    assert main(["verify"]) == 0
    with pytest.raises(SystemExit):
        main(["reset"])
    assert main(["reset", "--confirm"]) == 0
    assert "fixtures ok" in capsys.readouterr().out
    manifest = json.loads((fixtures / "manifest.json").read_text())
    manifest["files"][0]["sha256"] = "0" * 64
    (fixtures / "manifest.json").write_text(json.dumps(manifest))
    assert main(["seed"]) == 1
