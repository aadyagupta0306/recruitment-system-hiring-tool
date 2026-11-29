from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import JobStatus, JobType

if TYPE_CHECKING:
    from models.user import User


class ScheduledJob(TimestampMixin, Base):
    """Something the system must do at a future time (reminders, auto-close, summaries)."""
    __tablename__ = "scheduled_jobs"
    __table_args__ = (
        Index("ix_scheduled_jobs_due", "status", "run_at"),
        Index("ix_scheduled_jobs_target", "target_type", "target_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_type: Mapped[JobType] = mapped_column(enum_column(JobType))
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[JobStatus] = mapped_column(enum_column(JobStatus), default=JobStatus.PENDING)
    target_type: Mapped[Optional[str]] = mapped_column(String(50))  # e.g. "interview"
    target_id: Mapped[Optional[int]]
    payload: Mapped[Optional[Any]] = mapped_column(JSONB)
    # Unique key so the same reminder can never be scheduled twice
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    """Permanent record of important actions. Rows are only ever added, never edited."""
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_entity", "entity_type", "entity_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))  # None = system
    action: Mapped[str] = mapped_column(String(100))  # e.g. "application.outcome_changed"
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[Optional[int]]
    before: Mapped[Optional[Any]] = mapped_column(JSONB)
    after: Mapped[Optional[Any]] = mapped_column(JSONB)
    note: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    actor: Mapped[Optional["User"]] = relationship()

class Integration(TimestampMixin, Base):
    """A connected outside account, e.g. the info@ Google Calendar. Secrets are stored encrypted."""
    __tablename__ = "integrations"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True)  # e.g. "google_calendar"
    account_email: Mapped[Optional[str]] = mapped_column(String(255))
    secret: Mapped[Optional[str]] = mapped_column(Text)  # encrypted, never shown
    connected_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    connected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    last_error_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    connected_by: Mapped[Optional["User"]] = relationship()

class AppSetting(TimestampMixin, Base):
    """Small app-wide switches, e.g. whether email sending is on."""
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True)
    value: Mapped[Optional[Any]] = mapped_column(JSONB)
    updated_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))