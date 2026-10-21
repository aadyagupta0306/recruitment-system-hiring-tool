from database.connection import check_connection


def test_database_connection():
    assert check_connection() is True