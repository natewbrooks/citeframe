"""Reject accidental developer or production database targets before connection."""

import pytest
from tests.database import validate_test_database_url


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql://citeframe_dev:password@database/citeframe_dev",
        "postgresql://citeframe_test:password@example.com/citeframe_test",
        "postgresql://citeframe_test:password@test-database/production",
        "postgresql://citeframe_test:password@test-database/citeframe_test?hostaddr=203.0.113.1",
    ],
)
def test_unsafe_database_target_is_rejected(database_url):
    with pytest.raises(ValueError):
        validate_test_database_url(database_url)
