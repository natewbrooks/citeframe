"""Both adapters satisfy one contract. S3 uses a mocked transport, no network."""

import uuid

import pytest
from app.settings import load_settings
from app.storage import (
    LocalObjectStore,
    ObjectNotFound,
    S3ObjectStore,
    StorageUnavailable,
    build_object_store,
    new_object_key,
)
from botocore.exceptions import ConnectTimeoutError
from tests.s3_fake import BUCKET, FakeS3

S3_ENVIRONMENT = {
    "STORAGE_BACKEND": "s3",
    "S3_ENDPOINT": "https://s3.example.invalid",
    "S3_REGION": "us-east-1",
    "S3_BUCKET": BUCKET,
    "S3_ACCESS_KEY": "test-access",
    "S3_SECRET_KEY": "test-secret",
    "STORAGE_MAX_RETRIES": "2",
}


@pytest.fixture
def fake():
    return FakeS3()


@pytest.fixture(params=["local", "s3"])
def store(request, tmp_path, fake):
    if request.param == "local":
        return LocalObjectStore(tmp_path)
    return S3ObjectStore(load_settings(S3_ENVIRONMENT), fake)


def test_round_trip_and_absence(store):
    key = new_object_key("personal", uuid.uuid4())
    assert store.head(key) is None
    with pytest.raises(ObjectNotFound):
        store.get(key)
    assert store.delete(key) is False
    store.put(key, b"data")
    store.put(key, b"data2")
    assert store.get(key) == b"data2" and store.head(key) == 5
    assert store.delete(key) is True
    assert store.head(key) is None


@pytest.mark.parametrize("key", ["../x", "a/../b", "/abs", "a//b", "A/b", "", "."])
def test_unsafe_keys_rejected(store, key):
    for call in (store.put, store.get, store.head, store.delete):
        with pytest.raises(ValueError):
            call(key, b"x") if call == store.put else call(key)


def test_list_paginates_and_confines_prefix(store):
    for name in ("a/1", "a/2", "a/3", "ab/1", "b/1"):
        store.put(name, b"x")
    first = store.list("a/", None, 2)
    assert first.keys == ["a/1", "a/2"] and first.next_cursor == "a/2"
    second = store.list("a/", first.next_cursor, 2)
    assert second.keys == ["a/3"] and second.next_cursor is None
    with pytest.raises(ValueError):
        store.list("../", None, 5)


def test_factory_selects_adapter(tmp_path):
    assert isinstance(
        build_object_store(load_settings({"LOCAL_STORAGE_PATH": str(tmp_path)})),
        LocalObjectStore,
    )
    assert isinstance(build_object_store(load_settings(S3_ENVIRONMENT)), S3ObjectStore)


def test_s3_retries_transient_failure(fake):
    store = S3ObjectStore(load_settings(S3_ENVIRONMENT), fake)
    store.put("a/1", b"x")
    fake.faults = [503, ConnectTimeoutError(endpoint_url="https://s3.example.invalid")]
    fake.calls = 0
    assert store.get("a/1") == b"x"
    assert fake.calls == 3


def test_s3_exhausted_retries_are_uncertain_not_absent(fake):
    store = S3ObjectStore(load_settings(S3_ENVIRONMENT), fake)
    fake.faults = [500, 500, 500, 500]
    fake.calls = 0
    with pytest.raises(StorageUnavailable):
        store.head("a/1")
    assert fake.calls == 3
    fake.faults = [403]
    with pytest.raises(StorageUnavailable):
        store.get("a/1")
    fake.faults = [403]
    with pytest.raises(StorageUnavailable):
        store.put("a/1", b"x")
    fake.faults = [500] * 3
    with pytest.raises(StorageUnavailable):
        store.list("a/", None, 5)
