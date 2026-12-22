"""ObjectStore protocol and local-disk adapter for original files."""

import os
import re
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from app.settings import Settings

KEY_PATTERN = re.compile(r"[a-z0-9_-]+(/[a-z0-9_-]+)*")
PREFIX_PATTERN = re.compile(r"[a-z0-9_/-]*")
TEMP_PREFIX = ".tmp-"


class ObjectNotFound(Exception):
    """Confirmed absent. Any other failure is `StorageUnavailable` (uncertain)."""


class StorageUnavailable(Exception):
    """Storage failed, so presence of the object is unknown."""


@dataclass(frozen=True)
class ObjectPage:
    keys: list[str]
    next_cursor: str | None


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def head(self, key: str) -> int | None: ...
    def delete(self, key: str) -> bool: ...
    def list(self, prefix: str, cursor: str | None, limit: int) -> ObjectPage: ...


def new_object_key(scope: str, workspace: uuid.UUID) -> str:
    """Server-generated key. Display filenames never become part of a key."""
    return f"{scope}/{workspace.hex}/{uuid.uuid4().hex}"


def attachment_headers(display_name: str) -> dict[str, str]:
    """Safe download headers for a user-supplied display filename."""
    name = quote(Path(display_name.replace("\\", "/")).name or "download", safe="")
    return {
        "Content-Disposition": f"attachment; filename*=UTF-8''{name}",
        "X-Content-Type-Options": "nosniff",
        "Content-Type": "application/octet-stream",
    }


class LocalObjectStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        if not KEY_PATTERN.fullmatch(key):
            raise ValueError("Invalid object key")
        return self.root.joinpath(*key.split("/"))

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        temp = path.with_name(f"{TEMP_PREFIX}{uuid.uuid4().hex}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with temp.open("wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            temp.replace(path)
        except OSError as error:
            with suppress(OSError):
                temp.unlink(missing_ok=True)
            raise StorageUnavailable from error

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError) as error:
            raise ObjectNotFound from error
        except OSError as error:
            raise StorageUnavailable from error

    def head(self, key: str) -> int | None:
        try:
            return self._path(key).stat().st_size
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as error:
            raise StorageUnavailable from error

    def delete(self, key: str) -> bool:
        try:
            self._path(key).unlink()
            return True
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError as error:
            raise StorageUnavailable from error

    def list(self, prefix: str, cursor: str | None, limit: int) -> ObjectPage:
        """Keys under `prefix` in sorted order, strictly after `cursor`."""
        if not PREFIX_PATTERN.fullmatch(prefix):
            raise ValueError("Invalid object prefix")
        try:
            keys = sorted(
                key
                for path in self.root.rglob("*")
                if path.is_file()
                and not path.name.startswith(TEMP_PREFIX)
                and (key := path.relative_to(self.root).as_posix()).startswith(prefix)
                and (cursor is None or key > cursor)
            )
        except OSError as error:
            raise StorageUnavailable from error
        page = keys[:limit]
        return ObjectPage(page, page[-1] if len(keys) > limit else None)


def build_object_store(settings: Settings) -> ObjectStore:
    if settings.storage_backend != "local":
        raise NotImplementedError("S3 adapter is added separately")
    return LocalObjectStore(Path(settings.local_storage_path))
