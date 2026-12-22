"""Workspace operation exclusion on a dedicated direct connection."""

import os
import signal
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from app.constants import PERMIT_LOCK_NAMESPACE, WORKSPACE_LOCK_NAMESPACE

TRY_LOCK = text("SELECT pg_try_advisory_lock(:namespace, :key)")
UNLOCK = text("SELECT pg_advisory_unlock(:namespace, :key)")


class OperationBusy(Exception):
    """No permit or the workspace lock is held elsewhere. Retry later."""


class LockLost(Exception):
    """The lock connection failed. Nothing may be written from stale state."""


class SubprocessTimeout(Exception):
    """The child exceeded its deadline and was killed."""


def workspace_key(workspace_id: UUID) -> int:
    """Stable signed int4. A hash collision only over-serializes."""
    return int.from_bytes(workspace_id.bytes[:4], "big", signed=True)


class WorkflowConnection:
    """Holds locks for one operation. Never reconnects."""

    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """Short explicit transaction. Do not hold it across external I/O."""
        try:
            with self.connection.begin():
                yield self.connection
        except DBAPIError as error:
            if error.connection_invalidated or self.connection.closed:
                raise LockLost from error
            raise


def _try_lock(connection: Connection, namespace: int, key: int) -> bool:
    acquired = connection.execute(
        TRY_LOCK, {"namespace": namespace, "key": key}
    ).scalar_one()
    connection.commit()
    return acquired


def _unlock(connection: Connection, namespace: int, key: int) -> None:
    connection.execute(UNLOCK, {"namespace": namespace, "key": key})
    connection.commit()


@contextmanager
def workspace_operation(
    engine: Engine, workspace_id: UUID, permits: int | None = None
) -> Iterator[WorkflowConnection]:
    """Hold one of `permits` slots (if set), then the workspace lock, nonblocking.

    Raises `OperationBusy` without waiting. Locks are released in `finally`.
    """
    held: list[tuple[int, int]] = []
    connection = engine.connect()
    try:
        if permits is not None:
            slot = next(
                (
                    index
                    for index in range(permits)
                    if _try_lock(connection, PERMIT_LOCK_NAMESPACE, index)
                ),
                None,
            )
            if slot is None:
                raise OperationBusy
            held.append((PERMIT_LOCK_NAMESPACE, slot))
        key = workspace_key(workspace_id)
        if not _try_lock(connection, WORKSPACE_LOCK_NAMESPACE, key):
            raise OperationBusy
        held.append((WORKSPACE_LOCK_NAMESPACE, key))
        yield WorkflowConnection(connection)
    finally:
        try:
            if not connection.closed:
                if connection.in_transaction():
                    connection.rollback()
                for namespace, key in reversed(held):
                    _unlock(connection, namespace, key)
        except DBAPIError:
            pass  # A dead connection already released its session locks.
        finally:
            connection.close()


def run_bounded(
    args: Sequence[str], timeout_seconds: float, stdin: bytes | None = None
) -> subprocess.CompletedProcess[Any]:
    """Run a child in its own process group and kill the group on timeout."""
    with subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as child:
        try:
            stdout, stderr = child.communicate(stdin, timeout_seconds)
        except subprocess.TimeoutExpired as error:
            os.killpg(child.pid, signal.SIGKILL)
            child.communicate()
            raise SubprocessTimeout from error
        return subprocess.CompletedProcess(args, child.returncode, stdout, stderr)
