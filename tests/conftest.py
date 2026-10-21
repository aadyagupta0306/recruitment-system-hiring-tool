import pytest
from sqlalchemy.orm import Session

from database.connection import engine


@pytest.fixture
def db_session():
    """A database session whose changes are rolled back after each test."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()