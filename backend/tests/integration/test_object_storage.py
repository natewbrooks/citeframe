"""Stored originals survive a new store instance on the same volume path."""

import uuid

from app.storage import LocalObjectStore, new_object_key


def test_original_survives_restart(tmp_path):
    key = new_object_key("personal", uuid.uuid4())
    LocalObjectStore(tmp_path).put(key, b"original")
    assert LocalObjectStore(tmp_path).get(key) == b"original"
