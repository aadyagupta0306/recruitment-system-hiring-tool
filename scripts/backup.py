"""Save a copy of the live RMS database to the backups/ folder on this laptop.

Run:  python scripts/backup.py
"""
import glob
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent
BACKUPS = ROOT / "backups"
KEEP = 8  # how many backups to keep; older ones are removed


def find_pg_dump():
    found = shutil.which("pg_dump")
    if found:
        return found
    candidates = []
    for path in glob.glob(r"C:\Program Files\PostgreSQL\*\bin\pg_dump.exe"):
        version = Path(path).parent.parent.name.split(".")[0]
        if version.isdigit():
            candidates.append((int(version), path))
    return max(candidates)[1] if candidates else None


def main():
    load_dotenv(ROOT / ".env")

    if os.environ.get("RMS_TESTING") == "1" or os.environ.get("RMS_DEMO") == "1":
        sys.exit("RMS_TESTING / RMS_DEMO is on. Close this terminal, open a fresh one and try again.")

    raw = os.environ.get("DATABASE_URL")
    if not raw:
        sys.exit("DATABASE_URL is missing from .env")
    url = make_url(raw)

    pg_dump = find_pg_dump()
    if not pg_dump:
        sys.exit("Could not find pg_dump. It comes with PostgreSQL - check C:\\Program Files\\PostgreSQL\\")

    port = url.port or 5432
    if port == 6543:
        port = 5432  # Supabase's 6543 pooler doesn't work for backups; 5432 on the same host does

    BACKUPS.mkdir(exist_ok=True)
    out = BACKUPS / f"rms-{datetime.now():%Y-%m-%d-%H%M}.dump"

    env = {**os.environ, "PGPASSWORD": url.password or "", "PGSSLMODE": "require"}
    cmd = [
        pg_dump,
        "--host", url.host,
        "--port", str(port),
        "--username", url.username,
        "--dbname", url.database or "postgres",
        "--schema", "public",
        "--format", "custom",
        "--no-owner",
        "--no-privileges",
        "--file", str(out),
    ]

    print(f"Backing up the live database ({url.host}) ...")
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        out.unlink(missing_ok=True)
        print(result.stderr.strip())
        sys.exit("Backup failed. Nothing was saved.")

    size_kb = out.stat().st_size / 1024
    print(f"Saved {out.relative_to(ROOT)} ({size_kb:.0f} KB)")

    old = sorted(BACKUPS.glob("rms-*.dump"))[:-KEEP]
    for f in old:
        f.unlink()
        print(f"Removed old backup {f.name}")


if __name__ == "__main__":
    main()