import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import InterviewRecommendation, InterviewStatus

if TYPE_CHECKING:
    from models.candidate import Application
    from models.user import User

def _new_token() -> str:
    return secrets.token_urlsafe(16)


class Interview(TimestampMixin, Base):
    """One interview round for one application. Rescheduling updates this record."""
    __tablename__ = "interviews"
    __table_args__ = (
        # One live interview per round; a cancelled one can be replaced
        Index(
            "uq_interviews_one_active_per_round",
            "application_id",
            "round_number",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        CheckConstraint("status <> 'scheduled' OR scheduled_start IS NOT NULL", name="scheduled_needs_time"),
        CheckConstraint("scheduled_end IS NULL OR scheduled_end > scheduled_start", name="end_after_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    round_number: Mapped[int] = mapped_column(default=1)
    title: Mapped[Optional[str]] = mapped_column(String(150))  # e.g. "Round 1: Skills and Work"
    status: Mapped[InterviewStatus] = mapped_column(
        enum_column(InterviewStatus), default=InterviewStatus.AWAITING_BOOKING, index=True
    )
    scheduled_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    scheduled_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    booking_link: Mapped[Optional[str]] = mapped_column(String(500))
    meeting_link: Mapped[Optional[str]] = mapped_column(String(500))
    calendar_event_id: Mapped[Optional[str]] = mapped_column(String(255))
    reschedule_count: Mapped[int] = mapped_column(default=0)
    # Added in Phase 6
    duration_minutes: Mapped[int] = mapped_column(default=30, server_default="30")
    offered_slots: Mapped[Optional[Any]] = mapped_column(JSONB)  # slot start times (UTC, ISO text)
    booking_token: Mapped[Optional[str]] = mapped_column(String(40), unique=True, default=_new_token)
    instructions: Mapped[Optional[str]] = mapped_column(Text)
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    reschedule_note: Mapped[Optional[str]] = mapped_column(Text)  # the candidate's "when I'm free" message
    reschedule_requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    application: Mapped["Application"] = relationship()
    participants: Mapped[list["InterviewParticipant"]] = relationship(
        back_populates="interview", cascade="all, delete-orphan"
    )
    feedback: Mapped[list["InterviewFeedback"]] = relationship(
        back_populates="interview", cascade="all, delete-orphan"
    )


class InterviewParticipant(TimestampMixin, Base):
    """A founder taking part in an interview."""
    __tablename__ = "interview_participants"
    __table_args__ = (UniqueConstraint("interview_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    interview_id: Mapped[int] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    interview: Mapped["Interview"] = relationship(back_populates="participants")
    user: Mapped["User"] = relationship()


class InterviewFeedback(TimestampMixin, Base):
    """One interviewer's notes and recommendation."""
    __tablename__ = "interview_feedback"
    __table_args__ = (UniqueConstraint("interview_id", "interviewer_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    interview_id: Mapped[int] = mapped_column(
        ForeignKey("interviews.id", ondelete="CASCADE"), index=True
    )
    interviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    recommendation: Mapped[InterviewRecommendation] = mapped_column(enum_column(InterviewRecommendation))
    scores: Mapped[Optional[Any]] = mapped_column(JSONB)  # role-specific criteria, e.g. {"Ownership": 4}
    notes: Mapped[Optional[str]] = mapped_column(Text)

    interview: Mapped["Interview"] = relationship(back_populates="feedback")
    interviewer: Mapped["User"] = relationship()