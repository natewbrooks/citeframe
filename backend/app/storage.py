"""ObjectStore protocol with local-disk and S3-compatible adapters."""

import os
import re
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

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


class S3ObjectStore:
    """S3-compatible adapter. Bounded timeouts and retries, path-style addressing."""

    MAX_LIST_LIMIT = 1000
    ABSENT_CODES = {"404", "NoSuchKey", "NotFound"}

    def __init__(self, settings: Settings, transport: Any = None) -> None:
        """`transport` is a test hook that may register botocore event handlers."""
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key.get_secret_value(),
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            config=Config(
                connect_timeout=settings.storage_timeout_seconds,
                read_timeout=settings.storage_timeout_seconds,
                retries={
                    "mode": "standard",
                    "total_max_attempts": settings.storage_max_retries + 1,
                },
                s3={"addressing_style": "path"},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        if transport is not None:
            transport(self.client)

    @staticmethod
    def _key(key: str) -> str:
        if not KEY_PATTERN.fullmatch(key):
            raise ValueError("Invalid object key")
        return key

    def _is_absent(self, error: ClientError) -> bool:
        return str(error.response.get("Error", {}).get("Code")) in self.ABSENT_CODES

    def put(self, key: str, data: bytes) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=self._key(key), Body=data)
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable from error

    def get(self, key: str) -> bytes:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self._key(key))
            return response["Body"].read()
        except ClientError as error:
            if self._is_absent(error):
                raise ObjectNotFound from error
            raise StorageUnavailable from error
        except (BotoCoreError, OSError) as error:
            raise StorageUnavailable from error

    def head(self, key: str) -> int | None:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=self._key(key))
            return response["ContentLength"]
        except ClientError as error:
            if self._is_absent(error):
                return None
            raise StorageUnavailable from error
        except BotoCoreError as error:
            raise StorageUnavailable from error

    def delete(self, key: str) -> bool:
        """S3 deletes are idempotent, so presence is probed first."""
        if self.head(key) is None:
            return False
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self._key(key))
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable from error
        return True

    def list(self, prefix: str, cursor: str | None, limit: int) -> ObjectPage:
        """Keys under `prefix` in sorted order, strictly after `cursor`."""
        if not PREFIX_PATTERN.fullmatch(prefix):
            raise ValueError("Invalid object prefix")
        if not 0 < limit <= self.MAX_LIST_LIMIT:
            raise ValueError("Invalid list limit")
        try:
            response = self.client.list_objects_v2(
                Bucket=self.bucket,
                Prefix=prefix,
                MaxKeys=limit,
                StartAfter=cursor or "",
            )
        except (BotoCoreError, ClientError) as error:
            raise StorageUnavailable from error
        keys = [item["Key"] for item in response.get("Contents", [])]
        return ObjectPage(keys, keys[-1] if response.get("IsTruncated") else None)


def build_object_store(settings: Settings) -> ObjectStore:
    if settings.storage_backend == "s3":
        return S3ObjectStore(settings)
    return LocalObjectStore(Path(settings.local_storage_path))
