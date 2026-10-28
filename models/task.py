import secrets
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import ExtensionStatus, TaskBriefStatus, TaskRecommendation, TaskStatus

if TYPE_CHECKING:
    from models.candidate import Application
    from models.role import JobRole
    from models.user import User
    from models.file import StoredFile


def _new_token() -> str:
    return secrets.token_urlsafe(16)


class TaskBrief(TimestampMixin, Base):
    """A reusable trial-task brief, stored in the library under a job role."""
    __tablename__ = "task_briefs"
    __table_args__ = (
        # SOP: tasks involving real client work must be paid
        CheckConstraint("NOT involves_client_work OR is_paid", name="client_work_must_be_paid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_role_id: Mapped[int] = mapped_column(ForeignKey("job_roles.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    context: Mapped[Optional[str]] = mapped_column(Text)
    deliverables: Mapped[str] = mapped_column(Text)
    format_specs: Mapped[Optional[str]] = mapped_column(Text)
    evaluation_criteria: Mapped[Optional[str]] = mapped_column(Text)
    submission_instructions: Mapped[Optional[str]] = mapped_column(Text)
    default_deadline_hours: Mapped[int] = mapped_column(default=48)
    # Option 2: instructions as an uploaded PDF (None = written in the system)
    # use_alter avoids a loop, because stored_files already points at task tables
    instructions_file_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("stored_files.id", use_alter=True, name="fk_task_briefs_instructions_file_id")
    )
    reference_links: Mapped[Optional[Any]] = mapped_column(JSONB)  # ["https://drive.google.com/..."]

    is_paid: Mapped[bool] = mapped_column(default=False)
    payment_amount: Mapped[Optional[int]]
    payment_note: Mapped[Optional[str]] = mapped_column(String(200))
    involves_client_work: Mapped[bool] = mapped_column(default=False)

    contact_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    status: Mapped[TaskBriefStatus] = mapped_column(
        enum_column(TaskBriefStatus), default=TaskBriefStatus.DRAFT
    )
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    approved_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    job_role: Mapped["JobRole"] = relationship()
    contact_user: Mapped[Optional["User"]] = relationship(foreign_keys="TaskBrief.contact_user_id")
    created_by: Mapped[Optional["User"]] = relationship(foreign_keys="TaskBrief.created_by_id")
    approved_by: Mapped[Optional["User"]] = relationship(foreign_keys="TaskBrief.approved_by_id")
    instructions_file: Mapped[Optional["StoredFile"]] = relationship(foreign_keys="TaskBrief.instructions_file_id")


class TaskAssignment(TimestampMixin, Base):
    """A task decision for one application: sent, submitted, skipped, etc."""
    __tablename__ = "task_assignments"
    __table_args__ = (
        CheckConstraint("status <> 'skipped' OR skip_reason IS NOT NULL", name="skip_needs_reason"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    brief_id: Mapped[Optional[int]] = mapped_column(ForeignKey("task_briefs.id"))
    status: Mapped[TaskStatus] = mapped_column(
        enum_column(TaskStatus), default=TaskStatus.DRAFT, index=True
    )
    skip_reason: Mapped[Optional[str]] = mapped_column(Text)

    # Exact copy of the brief as the candidate received it
    brief_snapshot: Mapped[Optional[Any]] = mapped_column(JSONB)
    is_paid: Mapped[bool] = mapped_column(default=False)
    payment_terms: Mapped[Optional[str]] = mapped_column(String(200))

    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    original_deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    current_deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    is_late: Mapped[bool] = mapped_column(default=False)
    late_accepted_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    assigned_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))

    # Random string for the candidate's private submission link
    submission_token: Mapped[str] = mapped_column(String(40), unique=True, default=_new_token)

    application: Mapped["Application"] = relationship()
    brief: Mapped[Optional["TaskBrief"]] = relationship()
    extension: Mapped[Optional["TaskExtension"]] = relationship(
        back_populates="assignment", cascade="all, delete-orphan"
    )
    submissions: Mapped[list["TaskSubmission"]] = relationship(
        back_populates="assignment", order_by="TaskSubmission.id", cascade="all, delete-orphan"
    )
    scorecards: Mapped[list["TaskScorecard"]] = relationship(
        back_populates="assignment", cascade="all, delete-orphan"
    )


class TaskExtension(TimestampMixin, Base):
    """The single extension request a candidate may make for a task."""
    __tablename__ = "task_extensions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # unique=True enforces "one extension per task"
    assignment_id: Mapped[int] = mapped_column(
        ForeignKey("task_assignments.id", ondelete="CASCADE"), unique=True
    )
    requested_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[ExtensionStatus] = mapped_column(
        enum_column(ExtensionStatus), default=ExtensionStatus.REQUESTED
    )
    decided_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    assignment: Mapped["TaskAssignment"] = relationship(back_populates="extension")
    decided_by: Mapped[Optional["User"]] = relationship()


class TaskSubmission(TimestampMixin, Base):
    """What the candidate handed in. Uploaded files link here via stored_files."""
    __tablename__ = "task_submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    assignment_id: Mapped[int] = mapped_column(
        ForeignKey("task_assignments.id", ondelete="CASCADE"), index=True
    )
    links: Mapped[Optional[Any]] = mapped_column(JSONB)  # e.g. ["https://drive.google.com/..."]
    note: Mapped[Optional[str]] = mapped_column(Text)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    assignment: Mapped["TaskAssignment"] = relationship(back_populates="submissions")


TASK_SCORES = (
    "understanding_score",
    "creativity_score",
    "execution_score",
    "detail_score",
    "instructions_score",
)


class TaskScorecard(TimestampMixin, Base):
    """A founder's 5-part evaluation of a submission."""
    __tablename__ = "task_scorecards"
    __table_args__ = (
        UniqueConstraint("assignment_id", "reviewer_id"),  # each founder scores once
        *(CheckConstraint(f"{col} BETWEEN 1 AND 5", name=f"{col}_range") for col in TASK_SCORES),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    assignment_id: Mapped[int] = mapped_column(
        ForeignKey("task_assignments.id", ondelete="CASCADE"), index=True
    )
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    understanding_score: Mapped[int]
    creativity_score: Mapped[int]
    execution_score: Mapped[int]
    detail_score: Mapped[int]
    instructions_score: Mapped[int]
    average_score: Mapped[Decimal] = mapped_column(Numeric(3, 2))
    recommendation: Mapped[TaskRecommendation] = mapped_column(enum_column(TaskRecommendation))
    feedback: Mapped[Optional[str]] = mapped_column(Text)

    assignment: Mapped["TaskAssignment"] = relationship(back_populates="scorecards")
    reviewer: Mapped["User"] = relationship()