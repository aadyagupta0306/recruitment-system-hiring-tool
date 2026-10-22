"""Adds the default dropdown options. Safe to run more than once."""
from database.connection import SessionLocal
from services.lookups import ensure_defaults


def main() -> None:
    with SessionLocal() as db:
        added = ensure_defaults(db)
        db.commit()
        print(f"Added {added} default options")


if __name__ == "__main__":
    main()