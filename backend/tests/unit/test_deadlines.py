"""Pure due date rules with the fixed fixture date, never the system clock."""

import datetime

import pytest
from app.deadlines import check_as_of, compute_deadline

AS_OF = datetime.date(2026, 12, 22)


def day(text):
    return datetime.date.fromisoformat(text)


@pytest.mark.parametrize(
    "found,status,days,due,late,overdue",
    [
        ("2026-12-05", "open", 7, "2026-12-12", 10, True),
        ("2026-12-18", "open", 7, "2026-12-25", 0, False),
        ("2026-12-01", "open", 14, "2026-12-15", 7, True),
        ("2026-12-15", "open", 30, "2027-01-14", 0, False),
        ("2026-12-15", "open", 7, "2026-12-22", 0, False),
        ("2026-12-14", "open", 7, "2026-12-21", 1, True),
        ("2026-11-01", "resolved", 90, "2027-01-30", None, False),
        ("2026-12-05", "resolved", 7, "2026-12-12", None, False),
        ("2026-12-05", "open", None, None, None, None),
        ("2026-12-05", "resolved", None, None, None, False),
    ],
)
def test_compute_deadline(found, status, days, due, late, overdue):
    result = compute_deadline(day(found), status, days, AS_OF)
    assert result.due_on == (day(due) if due else None)
    assert result.days_overdue == late
    assert result.overdue is overdue


def test_as_of_bounds():
    assert check_as_of(day("2100-12-31")) == day("2100-12-31")
    for bad in ("1899-12-31", "2101-01-01"):
        with pytest.raises(ValueError):
            check_as_of(day(bad))
