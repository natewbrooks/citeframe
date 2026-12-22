"""Local object store: round trip, absence vs failure, traversal, pagination."""

import uuid

import pytest
from app.settings import load_settings
from app.storage import (
    LocalObjectStore,
    ObjectNotFound,
    StorageUnavailable,
    attachment_headers,
    build_object_store,
    new_object_key,
)


def test_put_get_head_delete(tmp_path):
    store = LocalObjectStore(tmp_path)
    key = new_object_key("personal", uuid.uuid4())
    assert store.head(key) is None
    store.put(key, b"data")
    store.put(key, b"data2")
    assert store.get(key) == b"data2" and store.head(key) == 5
    assert store.delete(key) is True and store.delete(key) is False
    with pytest.raises(ObjectNotFound):
        store.get(key)
    assert not list(tmp_path.rglob(".tmp-*"))


@pytest.mark.parametrize(
    "key", ["../x", "a/../b", "/abs", "a//b", "a/b/", "A/b", "a\\b", "a\x00b", "", "."]
)
def test_unsafe_keys_rejected(tmp_path, key):
    store = LocalObjectStore(tmp_path / "root")
    with pytest.raises(ValueError):
        store.put(key, b"x")
    assert not (tmp_path / "x").exists()


def test_generated_keys_ignore_display_names():
    key = new_object_key("curated", uuid.uuid4())
    assert key.startswith("curated/") and key != new_object_key("curated", uuid.uuid4())
    headers = attachment_headers('../../etc/pass wd"\r\n.pdf')
    assert headers["Content-Disposition"].startswith("attachment; filename*=UTF-8''")
    assert "\r" not in str(headers) and "/" not in headers["Content-Disposition"][40:]


def test_storage_failure_is_uncertain_not_absent(tmp_path):
    (tmp_path / "blocked").write_text("file")
    store = LocalObjectStore(tmp_path)
    with pytest.raises(StorageUnavailable):
        store.put("blocked/key", b"x")


def test_list_paginates_by_prefix(tmp_path):
    store = LocalObjectStore(tmp_path)
    for name in ("a/1", "a/2", "a/3", "b/1"):
        store.put(name, b"x")
    first = store.list("a/", None, 2)
    assert first.keys == ["a/1", "a/2"] and first.next_cursor == "a/2"
    second = store.list("a/", first.next_cursor, 2)
    assert second.keys == ["a/3"] and second.next_cursor is None
    assert store.list("", None, 10).keys == ["a/1", "a/2", "a/3", "b/1"]


def test_factory_uses_configured_path(tmp_path):
    settings = load_settings({"LOCAL_STORAGE_PATH": str(tmp_path)})
    assert build_object_store(settings).list("", None, 5).keys == []
