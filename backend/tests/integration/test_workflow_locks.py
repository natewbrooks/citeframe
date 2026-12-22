"""Workspace locks and permits against real competing PostgreSQL sessions."""

from uuid import uuid4

import pytest
from app.workflow import LockLost, OperationBusy, workspace_operation
from sqlalchemy import text


def test_same_workspace_is_exclusive_and_others_proceed(migrated_database):
    first, second = uuid4(), uuid4()
    with workspace_operation(migrated_database, first):
        with pytest.raises(OperationBusy):
            with workspace_operation(migrated_database, first):
                pass
        with workspace_operation(migrated_database, second):
            pass
    with workspace_operation(migrated_database, first):
        pass


def test_permit_limits_concurrency_and_is_released_when_workspace_busy(
    migrated_database,
):
    first, second, third = uuid4(), uuid4(), uuid4()
    with workspace_operation(migrated_database, first, permits=2):
        with pytest.raises(OperationBusy):
            with workspace_operation(migrated_database, first, permits=2):
                pass
        with workspace_operation(migrated_database, second, permits=2):
            with pytest.raises(OperationBusy):
                with workspace_operation(migrated_database, third, permits=2):
                    pass
    with workspace_operation(migrated_database, third, permits=2):
        pass


def test_lock_released_on_error(migrated_database):
    workspace = uuid4()
    with pytest.raises(RuntimeError):
        with workspace_operation(migrated_database, workspace):
            raise RuntimeError
    with workspace_operation(migrated_database, workspace):
        pass


def test_no_transaction_is_open_during_external_io(migrated_database):
    with workspace_operation(migrated_database, uuid4()) as operation:
        with operation.transaction() as connection:
            connection.execute(text("SELECT 1"))
        assert not operation.connection.in_transaction()


def test_lost_connection_fails_without_reconnecting(migrated_database):
    workspace = uuid4()
    with workspace_operation(migrated_database, workspace) as operation:
        pid = operation.connection.exec_driver_sql("SELECT pg_backend_pid()").scalar()
        operation.connection.commit()
        with migrated_database.connect() as other:
            other.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            other.commit()
        with pytest.raises(LockLost):
            with operation.transaction() as connection:
                connection.execute(text("SELECT 1"))
    with workspace_operation(migrated_database, workspace):
        pass
