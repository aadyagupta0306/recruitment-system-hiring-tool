import os
os.environ["RMS_TESTING"] = "1"  # must come first: tests use the local test database, never Supabase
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



@pytest.fixture
def signed_in_client(db_session):
    """A browser that's signed in as a test founder, using the test database session."""
    from fastapi.testclient import TestClient

    from database.connection import get_db
    from main import app
    from routes.deps import current_user
    from tests.factories import make_user

    founder = make_user(db_session)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[current_user] = lambda: founder
    try:
        yield TestClient(app), founder
    finally:
        app.dependency_overrides.clear()



@pytest.fixture
def public_client(db_session):
    """A browser that is NOT signed in, using the test database session."""
    from fastapi.testclient import TestClient

    from database.connection import get_db
    from main import app

    app.dependency_overrides[get_db] = lambda: db_session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()



@pytest.fixture(autouse=True)
def memory_storage():
    """Every test gets a fresh in-memory file store, so tests never touch Supabase Storage."""
    from services import storage

    store = storage.MemoryStore()
    storage.set_store(store)
    yield store
    storage.set_store(None)

@pytest.fixture(autouse=True)
def no_real_calendar():
    """Every test runs as if the calendar is not connected, unless it swaps in a fake."""
    from services import google_calendar as calendar_service
    calendar_service.set_override(None)
    yield
    calendar_service.clear_override()