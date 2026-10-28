"""Each founder's in-app notifications."""
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from models import Notification, User
from services.clock import now_utc


def unread_count(db: Session, user: User) -> int:
    return db.scalar(select(func.count(Notification.id))
                     .where(Notification.user_id == user.id, Notification.read_at.is_(None))) or 0


def list_for(db: Session, user: User, limit: int = 50) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.user_id == user.id)
                           .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit)))


def mark_read(db: Session, notification: Notification, user: User) -> bool:
    """Only the person it was sent to can mark it read. Returns False otherwise."""
    if notification.user_id != user.id:
        return False
    if notification.read_at is None:
        notification.read_at = now_utc()
        db.flush()
    return True


def mark_all_read(db: Session, user: User) -> None:
    db.execute(update(Notification)
               .where(Notification.user_id == user.id, Notification.read_at.is_(None))
               .values(read_at=now_utc()))