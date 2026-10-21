"""Adds the four founders to the users table. Safe to run more than once."""
from sqlalchemy import select

from database.connection import SessionLocal
from models import User
from models.enums import AccessLevel

FOUNDERS = [
    # (name, is Hiring Director?)
    ("Kush", False),
    ("Anushka", False),
    ("Aadya", False),
    ("Ishaan", True),
]


def main() -> None:
    with SessionLocal() as db:
        for name, is_hiring_director in FOUNDERS:
            user = db.scalar(select(User).where(User.full_name == name))
            if user is None:
                db.add(User(
                    full_name=name,
                    access_level=AccessLevel.FOUNDER,
                    is_hiring_director=is_hiring_director,
                ))
                print(f"Added {name}")
            else:
                user.is_hiring_director = is_hiring_director
                print(f"{name} already exists — updated")
        db.commit()


if __name__ == "__main__":
    main()