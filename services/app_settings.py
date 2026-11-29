"""Small app-wide switches stored in the database, e.g. whether email sending is on."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from models import AppSetting, User


def get(db: Session, key: str, default=None):
    row = db.scalar(select(AppSetting).where(AppSetting.key == key))
    return row.value if row is not None else default


def put(db: Session, key: str, value, actor: User | None = None) -> None:
    row = db.scalar(select(AppSetting).where(AppSetting.key == key)) or AppSetting(key=key)
    row.value = value
    row.updated_by_id = actor.id if actor else None
    db.add(row)
    db.flush()