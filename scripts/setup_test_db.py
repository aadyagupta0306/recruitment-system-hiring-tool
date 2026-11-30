"""Create or update all tables in the LOCAL test database. Run: python scripts/setup_test_db.py"""
import os
import sys
from pathlib import Path

os.environ["RMS_TESTING"] = "1"  # use TEST_DATABASE_URL, never Supabase
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from database.connection import DATABASE_URL, check_connection  # noqa: E402

print("Test database:", make_url(DATABASE_URL).render_as_string(hide_password=True))
check_connection()
command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
print("✅ Test database is ready.")