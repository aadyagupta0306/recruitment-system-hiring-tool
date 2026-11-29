"""All app settings, read from .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")


def _required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Check your .env file.")
    return value


GOOGLE_CLIENT_ID = _required("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = _required("GOOGLE_CLIENT_SECRET")
SESSION_SECRET = _required("SESSION_SECRET")
ALLOWED_LOGIN_EMAIL = os.getenv("ALLOWED_LOGIN_EMAIL", "info@beingcompany.in").strip().lower()
HTTPS_ONLY = os.getenv("HTTPS_ONLY", "false").lower() == "true"
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").strip().lower()
IS_PRODUCTION = ENVIRONMENT == "production"


# File storage (Supabase Storage). "memory" keeps files in RAM — only for local experiments.
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "memory").strip().lower()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SECRET_KEY = os.getenv("SUPABASE_SECRET_KEY", "").strip()
STORAGE_BUCKET = os.getenv("STORAGE_BUCKET", "candidate-files").strip()

if IS_PRODUCTION and STORAGE_BACKEND != "supabase":
    raise RuntimeError("Production must use STORAGE_BACKEND=supabase, or uploaded files would be lost.")

# The address candidates use to open their links (used in emails sent by the job runner)
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
# Only the live server runs the background job runner
RUN_JOBS = os.getenv("RUN_JOBS", "false").strip().lower() == "true"