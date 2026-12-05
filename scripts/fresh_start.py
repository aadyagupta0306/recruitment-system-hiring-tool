"""Wipe all TEST data from the live RMS so it starts fresh.

Keeps: logins (users), settings, dropdown lists, the Google connection
and the default email templates. Wipes everything else.

Run:  python scripts/backup.py        <- always first
      python scripts/fresh_start.py
"""
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parent.parent

# Tables that are KEPT. Everything else in the database is emptied.
KEEP = {
    "users",
    "lookup_options",
    "email_templates",
    "app_settings",
    "integrations",
    "alembic_version",
}


def has_recent_backup():
    files = list((ROOT / "backups").glob("rms-*.dump"))
    if not files:
        return False
    newest = max(f.stat().st_mtime for f in files)
    return time.time() - newest < 3600


def main():
    load_dotenv(ROOT / ".env")

    if os.environ.get("RMS_TESTING") == "1" or os.environ.get("RMS_DEMO") == "1":
        sys.exit("RMS_TESTING / RMS_DEMO is on. Close this terminal, open a fresh one and try again.")

    raw = os.environ.get("DATABASE_URL")
    if not raw:
        sys.exit("DATABASE_URL is missing from .env")

    if not has_recent_backup():
        sys.exit("No backup from the last hour. Run  python scripts/backup.py  first.")

    engine = create_engine(raw)
    insp = inspect(engine)
    tables = set(insp.get_table_names(schema="public"))

    missing = KEEP - tables
    if missing:
        print("These tables I expected to KEEP don't exist:", sorted(missing))
        print("All tables in the database:", sorted(tables))
        sys.exit("Nothing was deleted. Send these two lines to Claude.")

    wipe = sorted(tables - KEEP)

    # Safety: a kept table must never point at a table we're emptying
    # (the only allowed one is role-specific email templates, handled below).
    template_cols = {c["name"] for c in insp.get_columns("email_templates", schema="public")}
    for table in KEEP:
        for fk in insp.get_foreign_keys(table, schema="public"):
            if fk["referred_table"] not in wipe:
                continue
            if table == "email_templates" and fk["constrained_columns"] == ["job_role_id"]:
                continue
            sys.exit(f"Stopped: '{table}' links to '{fk['referred_table']}'. Nothing was deleted. Send this to Claude.")

    with engine.connect() as conn:
        counts = {t: conn.execute(text(f'SELECT count(*) FROM "{t}"')).scalar() for t in wipe}
        role_templates = 0
        if "job_role_id" in template_cols:
            role_templates = conn.execute(
                text("SELECT count(*) FROM email_templates WHERE job_role_id IS NOT NULL")
            ).scalar()

    print(f"\nDatabase: {make_url(raw).host}\n")
    print("WILL BE EMPTIED:")
    for t in wipe:
        print(f"  {t:<30} {counts[t]} rows")
    if role_templates:
        print(f"  {'email_templates (role-specific)':<30} {role_templates} rows")
    print("\nKEPT:", ", ".join(sorted(KEEP - {"alembic_version"})))
    print()

    answer = input("Type FRESH START to wipe everything above (anything else cancels): ")
    if answer.strip() != "FRESH START":
        sys.exit("Cancelled. Nothing was deleted.")

    # Everything below is ONE transaction: if any step fails, nothing is deleted.
    with engine.begin() as conn:
        # 1. Role-specific email templates (the defaults are kept)
        if role_templates:
            conn.execute(text("DELETE FROM email_templates WHERE job_role_id IS NOT NULL"))

        # 2. Break links between the tables being emptied (e.g. files <-> task briefs),
        #    so they can be deleted in any order.
        for t in wipe:
            cols = {c["name"]: c for c in insp.get_columns(t, schema="public")}
            for fk in insp.get_foreign_keys(t, schema="public"):
                if fk["referred_table"] not in wipe:
                    continue
                for col in fk["constrained_columns"]:
                    if cols[col]["nullable"]:
                        conn.execute(text(f'UPDATE "{t}" SET "{col}" = NULL WHERE "{col}" IS NOT NULL'))

        # 3. Delete rows, retrying until every table is empty (children go before parents).
        remaining = list(wipe)
        while remaining:
            progress = False
            for t in list(remaining):
                savepoint = conn.begin_nested()
                try:
                    conn.execute(text(f'DELETE FROM "{t}"'))
                    savepoint.commit()
                    remaining.remove(t)
                    progress = True
                except IntegrityError:
                    savepoint.rollback()
            if not progress:
                raise RuntimeError(f"Could not empty these tables: {remaining}. Nothing was deleted.")

    print("\nDone. The RMS is fresh. Logins, settings and email templates are kept.")


if __name__ == "__main__":
    main()