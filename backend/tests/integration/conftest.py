"""Only the Compose test service may supply an integration database."""

import os

import psycopg
import pytest
from tests.database import validate_test_database_url


@pytest.fixture
def database_url():
    return validate_test_database_url(os.environ.get("TEST_DATABASE_URL", ""))


@pytest.fixture
def database_connection(database_url):
    with psycopg.connect(database_url) as connection:
        try:
            yield connection
        finally:
            connection.rollback()
