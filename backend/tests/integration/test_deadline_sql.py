"""The SQL deadline expression agrees with the Python rule on real PostgreSQL."""

import datetime
import itertools

import sqlalchemy as sa
from app.deadlines import compute_deadline, deadline_columns

AS_OF = datetime.date(2026, 12, 22)
POLICY = {"critical": 7, "high": 14}
FOUND = [datetime.date(2026, 12, d) for d in (1, 5, 8, 15, 22)]


def test_sql_matches_python(migrated_database):
    rows = list(
        itertools.product(("critical", "high", "low"), ("open", "resolved"), FOUND)
    )
    values = sa.values(
        sa.column("severity", sa.Text),
        sa.column("status", sa.Text),
        sa.column("discovered_on", sa.Date),
        name="f",
    ).data(rows)
    policy = sa.values(
        sa.column("severity", sa.Text), sa.column("days", sa.Integer), name="p"
    ).data(list(POLICY.items()))
    due_on, days, overdue = deadline_columns(
        AS_OF, values.c.discovered_on, values.c.status, policy.c.days
    )
    query = sa.select(
        values.c.severity,
        values.c.status,
        values.c.discovered_on,
        due_on,
        days,
        overdue,
    ).select_from(values.outerjoin(policy, policy.c.severity == values.c.severity))
    with migrated_database.connect() as connection:
        result = connection.execute(query).all()
    assert len(result) == len(rows)
    for severity, status, found, due, late, over in result:
        expected = compute_deadline(found, status, POLICY.get(severity), AS_OF)
        assert (due, late, over) == (
            expected.due_on,
            expected.days_overdue,
            expected.overdue,
        )
