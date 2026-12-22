"""Due date and overdue rules. One Python function and one SQL expression."""

import datetime
from dataclasses import dataclass

import sqlalchemy as sa

from app.constants import DISCOVERY_DATES
from app.models import Finding, PolicyRule


@dataclass(frozen=True)
class Deadline:
    """Null `due_on` means unknown policy. Open and unknown gives a null `overdue`."""

    due_on: datetime.date | None
    days_overdue: int | None
    overdue: bool | None


def check_as_of(as_of: datetime.date) -> datetime.date:
    if not DISCOVERY_DATES[0] <= as_of <= DISCOVERY_DATES[1]:
        raise ValueError("as_of is out of range")
    return as_of


def compute_deadline(
    discovered_on: datetime.date,
    status: str,
    policy_days: int | None,
    as_of: datetime.date,
) -> Deadline:
    """Due today is not overdue. Resolved findings keep a due date but never overdue."""
    due_on = None
    if policy_days is not None:
        due_on = discovered_on + datetime.timedelta(days=policy_days)
    if status != "open":
        return Deadline(due_on, None, False)
    if due_on is None:
        return Deadline(None, None, None)
    days = max(0, (as_of - due_on).days)
    return Deadline(due_on, days, days > 0)


def deadline_columns(
    as_of: datetime.date,
    discovered_on=Finding.discovered_on,
    status=Finding.status,
    policy_days=PolicyRule.remediation_days,
):
    """`(due_on, days_overdue, overdue)` SQL expressions matching `compute_deadline`.
    Pass `policy_days` from a LEFT JOIN so a missing policy stays null."""
    day = sa.bindparam("as_of", check_as_of(as_of), type_=sa.Date)
    due_on = sa.case((policy_days.is_not(None), discovered_on + policy_days))
    is_open = status == "open"
    late = sa.type_coerce(day - due_on, sa.Integer)
    days = sa.case((sa.and_(is_open, due_on.is_not(None)), sa.func.greatest(0, late)))
    overdue = sa.case((~is_open, False), (due_on.is_(None), None), else_=days > 0)
    return due_on, days, overdue


def with_policy(query):
    """LEFT JOIN a findings query to the policy rule for its workspace and severity."""
    return query.outerjoin(
        PolicyRule,
        sa.and_(
            PolicyRule.workspace_id == Finding.workspace_id,
            PolicyRule.severity == Finding.severity,
        ),
    )
