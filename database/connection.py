import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

# .env lives in the project root, one folder above this file
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# Tests (and the test-database setup script) set RMS_TESTING=1, so they use the local test database
TESTING = os.getenv("RMS_TESTING") == "1"

if TESTING:
    DATABASE_URL = os.getenv("TEST_DATABASE_URL")
    if not DATABASE_URL:
        raise RuntimeError("TEST_DATABASE_URL is not set. Add it to your .env file.")
    if make_url(DATABASE_URL).host not in ("localhost", "127.0.0.1"):
        raise RuntimeError("TEST_DATABASE_URL must point at your own laptop (localhost), never at Supabase.")
else:
    DATABASE_URL = os.getenv("DATABASE_URL")
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not set. Check your .env file.")

# The engine manages connections to the database.
# pool_pre_ping checks a connection is alive before using it.
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# SessionLocal creates "sessions" — a session is one unit of work with the database.
SessionLocal = sessionmaker(bind=engine, autoflush=False)


def check_connection() -> bool:
    """Run the simplest possible query to prove the database is reachable."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return True


def get_db():
    """Gives each web request its own database session, closed afterwards."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()