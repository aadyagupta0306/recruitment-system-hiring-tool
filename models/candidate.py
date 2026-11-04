from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import ApplicationOutcome, DuplicateMatchReason, DuplicateStatus

if TYPE_CHECKING:
    from models.form import FormVersion, Question
    from models.lookup import LookupOption
    from models.role import HiringRound, WorkflowStage
    from models.user import User


class Candidate(TimestampMixin, Base):
    """The person. One record per person, shared across all their applications."""
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str] = mapped_column(String(255), unique=True)  # stored lowercase
    phone: Mapped[str] = mapped_column(String(30), index=True)

    applications: Mapped[list["Application"]] = relationship(
        back_populates="candidate", order_by="Application.id"
    )


class Application(TimestampMixin, Base):
    """One candidate's application to one hiring round."""
    __tablename__ = "applications"
    __table_args__ = (UniqueConstraint("candidate_id", "hiring_round_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), index=True)
    hiring_round_id: Mapped[int] = mapped_column(ForeignKey("hiring_rounds.id"), index=True)
    form_version_id: Mapped[int] = mapped_column(ForeignKey("form_versions.id"))
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Pipeline position and overall outcome are deliberately separate
    current_stage_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workflow_stages.id"))
    outcome: Mapped[ApplicationOutcome] = mapped_column(
        enum_column(ApplicationOutcome), default=ApplicationOutcome.ACTIVE, index=True
    )
    rejection_reason_id: Mapped[Optional[int]] = mapped_column(ForeignKey("lookup_options.id"))
    rejection_note: Mapped[Optional[str]] = mapped_column(Text)

    # Sensitive: will be hidden from restricted users later
    expected_pay: Mapped[Optional[str]] = mapped_column(String(100))

    # Source attribution
    source_channel_id: Mapped[Optional[int]] = mapped_column(ForeignKey("lookup_options.id"))
    source_post_id: Mapped[Optional[int]] = mapped_column(ForeignKey("lookup_options.id"))
    source_other: Mapped[Optional[str]] = mapped_column(String(200))

    is_repeat_applicant: Mapped[bool] = mapped_column(default=False)
    # Manual flag only. Triggers nothing and changes no status.
    coordinated_on_whatsapp: Mapped[bool] = mapped_column(default=False)

    candidate: Mapped["Candidate"] = relationship(back_populates="applications")
    hiring_round: Mapped["HiringRound"] = relationship()
    form_version: Mapped["FormVersion"] = relationship()
    current_stage: Mapped[Optional["WorkflowStage"]] = relationship()
    rejection_reason: Mapped[Optional["LookupOption"]] = relationship(
        foreign_keys="Application.rejection_reason_id"
    )
    source_channel: Mapped[Optional["LookupOption"]] = relationship(
        foreign_keys="Application.source_channel_id"
    )
    source_post: Mapped[Optional["LookupOption"]] = relationship(
        foreign_keys="Application.source_post_id"
    )
    answers: Mapped[list["Answer"]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )
    stage_changes: Mapped[list["StageChange"]] = relationship(
        back_populates="application", order_by="StageChange.id", cascade="all, delete-orphan"
    )
    reviews: Mapped[list["ApplicationReview"]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )
    # When the candidate ticked the privacy consent box
    consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # The latest founder note, shown on the Candidates list
    note: Mapped[Optional[str]] = mapped_column(Text)
    note_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    note_updated_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    note_updated_by: Mapped[Optional["User"]] = relationship(foreign_keys="Application.note_updated_by_id")


class Answer(TimestampMixin, Base):
    """One answer, tied to the exact question the candidate saw."""
    __tablename__ = "answers"
    __table_args__ = (UniqueConstraint("application_id", "question_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    question_id: Mapped[int] = mapped_column(ForeignKey("questions.id"))
    # Text, number, list of choices, or {"file_id": 12} for uploads
    value: Mapped[Any] = mapped_column(JSONB)

    application: Mapped["Application"] = relationship(back_populates="answers")
    question: Mapped["Question"] = relationship()


class StageChange(Base):
    """History: every change to an application's stage or outcome."""
    __tablename__ = "stage_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    from_stage_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workflow_stages.id"))
    to_stage_id: Mapped[Optional[int]] = mapped_column(ForeignKey("workflow_stages.id"))
    from_outcome: Mapped[Optional[ApplicationOutcome]] = mapped_column(enum_column(ApplicationOutcome))
    to_outcome: Mapped[Optional[ApplicationOutcome]] = mapped_column(enum_column(ApplicationOutcome))
    changed_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))  # None = system
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    application: Mapped["Application"] = relationship(back_populates="stage_changes")
    changed_by: Mapped[Optional["User"]] = relationship()


REVIEW_SCORES = (
    "portfolio_score",
    "skills_score",
    "communication_score",
    "availability_score",
    "compensation_fit_score",
)


class ApplicationReview(TimestampMixin, Base):
    """Optional 1–5 quick ratings from a reviewer. Advisory only."""
    __tablename__ = "application_reviews"
    __table_args__ = tuple(
        CheckConstraint(f"{col} BETWEEN 1 AND 5", name=f"{col}_range") for col in REVIEW_SCORES
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    portfolio_score: Mapped[Optional[int]]
    skills_score: Mapped[Optional[int]]
    communication_score: Mapped[Optional[int]]
    availability_score: Mapped[Optional[int]]
    compensation_fit_score: Mapped[Optional[int]]
    comment: Mapped[Optional[str]] = mapped_column(Text)

    application: Mapped["Application"] = relationship(back_populates="reviews")
    reviewer: Mapped["User"] = relationship()


class DuplicateFlag(TimestampMixin, Base):
    """A possible duplicate person for HR to confirm. Never merged automatically."""
    __tablename__ = "duplicate_flags"
    __table_args__ = (UniqueConstraint("candidate_id", "matched_candidate_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), index=True)
    matched_candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"))
    match_reason: Mapped[DuplicateMatchReason] = mapped_column(enum_column(DuplicateMatchReason))
    status: Mapped[DuplicateStatus] = mapped_column(
        enum_column(DuplicateStatus), default=DuplicateStatus.OPEN
    )
    resolved_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    candidate: Mapped["Candidate"] = relationship(foreign_keys="DuplicateFlag.candidate_id")
    matched_candidate: Mapped["Candidate"] = relationship(
        foreign_keys="DuplicateFlag.matched_candidate_id"
    )