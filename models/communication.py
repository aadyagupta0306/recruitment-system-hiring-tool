
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, String, Text,
    UniqueConstraint, func, text
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import EmailStatus

if TYPE_CHECKING:
    from models.candidate import Application
    from models.role import JobRole
    from models.user import User


class EmailTemplate(TimestampMixin, Base):
    """An editable email template. job_role_id = None means the default for all roles."""
    __tablename__ = "email_templates"
    __table_args__ = (
        UniqueConstraint("key", "job_role_id"),
        # Only one default (non-role-specific) template per key
        Index(
            "uq_email_templates_one_default_per_key",
            "key",
            unique=True,
            postgresql_where=text("job_role_id IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80))  # e.g. "application_received"
    name: Mapped[str] = mapped_column(String(150))
    job_role_id: Mapped[Optional[int]] = mapped_column(ForeignKey("job_roles.id"))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    requires_approval: Mapped[bool] = mapped_column(default=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    updated_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))

    job_role: Mapped[Optional["JobRole"]] = relationship()


class EmailMessage(TimestampMixin, Base):
    """The outbox: one row per email, with its approval and delivery status."""
    __tablename__ = "email_messages"
    __table_args__ = (
        CheckConstraint(
            "status NOT IN ('approved', 'sent') OR NOT requires_approval OR approved_by_id IS NOT NULL",
            name="approval_required_before_send",
        ),
        CheckConstraint("status <> 'sent' OR sent_at IS NOT NULL", name="sent_needs_timestamp"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    template_id: Mapped[Optional[int]] = mapped_column(ForeignKey("email_templates.id"))
    template_key: Mapped[Optional[str]] = mapped_column(String(80))

    to_email: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)  # exact rendered text, kept even if the template changes
    attachment_file_ids: Mapped[Optional[Any]] = mapped_column(JSONB)  # stored_files ids sent as attachments

    status: Mapped[EmailStatus] = mapped_column(
        enum_column(EmailStatus), default=EmailStatus.DRAFT, index=True
    )
    requires_approval: Mapped[bool] = mapped_column(default=True)
    approved_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    batch_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)  # bulk approvals

    # Unique key that makes duplicate sends impossible
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    attempt_count: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(255))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))  # None = system

    application: Mapped[Optional["Application"]] = relationship()
    template: Mapped[Optional["EmailTemplate"]] = relationship()
    approved_by: Mapped[Optional["User"]] = relationship(
        foreign_keys="EmailMessage.approved_by_id"
    )
    created_by: Mapped[Optional["User"]] = relationship(
        foreign_keys="EmailMessage.created_by_id"
    )


class Notification(Base):
    """An in-app alert for a founder, linking to the record that needs attention."""
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(60))  # e.g. "task_submitted", "email_failed"
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[Optional[str]] = mapped_column(Text)
    link: Mapped[Optional[str]] = mapped_column(String(500))
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship()
