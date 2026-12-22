"""Cleaned parser text must store in real PostgreSQL."""

import psycopg
import pytest
from app.security import clean_text

DIRTY = "a\x00b\ud800c"


def test_cleaned_text_stores_and_dirty_text_does_not(database_connection):
    with pytest.raises((psycopg.DataError, UnicodeEncodeError)):
        database_connection.execute("SELECT %s::text", (DIRTY,))
    database_connection.rollback()
    row = database_connection.execute(
        "SELECT %s::text, %s::jsonb ->> 'k'",
        (clean_text(DIRTY), '{"k": "%s"}' % clean_text(DIRTY)),
    ).fetchone()
    assert row == ("ab\ufffdc", "ab\ufffdc")
