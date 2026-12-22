"""Guard the disposable integration database target before connecting."""

from psycopg.conninfo import conninfo_to_dict


def validate_test_database_url(database_url: str) -> str:
    connection = conninfo_to_dict(database_url)
    if (
        connection.get("host") != "test-database"
        or connection.get("dbname") != "citeframe_test"
        or connection.get("user") != "citeframe_test"
        or connection.get("service") is not None
        or connection.get("hostaddr") is not None
    ):
        raise ValueError("Integration tests require the isolated Compose test database")
    return database_url
