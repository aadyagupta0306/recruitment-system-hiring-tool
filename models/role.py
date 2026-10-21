import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Optional
from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import EmploymentType, RecordStatus, StageType, TaskPolicy
if TYPE_CHECKING:
    from models.user import User

def _new_public_token() -> str:
    return secrets.token_urlsafe(16)


class JobRole(TimestampMixin, Base):
    """A position BEING. hires for, e.g. Graphic Designer. (Not a permission role.)"""
    __tablename__ = "job_roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[Optional[str]] = mapped_column(Text)
    responsibilities: Mapped[Optional[str]] = mapped_column(Text)
    required_skills: Mapped[Optional[str]] = mapped_column(Text)
    employment_type: Mapped[EmploymentType] = mapped_column(enum_column(EmploymentType))

    compensation_min: Mapped[Optional[int]]
    compensation_max: Mapped[Optional[int]]
    compensation_unit: Mapped[Optional[str]] = mapped_column(String(30))  # "per month", "per project"
    positions_count: Mapped[Optional[int]]

    # The role-responsible cofounder
    owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))

    default_task_policy: Mapped[TaskPolicy] = mapped_column(
        enum_column(TaskPolicy), default=TaskPolicy.OPTIONAL
    )
    default_interview_rounds: Mapped[int] = mapped_column(default=1)
    portfolio_required: Mapped[bool] = mapped_column(default=True)
    status: Mapped[RecordStatus] = mapped_column(
        enum_column(RecordStatus), default=RecordStatus.DRAFT
    )
    internal_notes: Mapped[Optional[str]] = mapped_column(Text)

    owner: Mapped[Optional["User"]] = relationship()
    rounds: Mapped[list["HiringRound"]] = relationship(
        back_populates="job_role", order_by="HiringRound.id"
    )


class HiringRound(TimestampMixin, Base):
    """One batch of hiring for a job role. A role can have several open at once."""
    __tablename__ = "hiring_rounds"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_role_id: Mapped[int] = mapped_column(ForeignKey("job_roles.id"), index=True)
    name: Mapped[str] = mapped_column(String(150))
    status: Mapped[RecordStatus] = mapped_column(
        enum_column(RecordStatus), default=RecordStatus.DRAFT
    )
    opens_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    response_days: Mapped[int] = mapped_column(default=5)

    # Blank = use the job role's default
    task_policy: Mapped[Optional[TaskPolicy]] = mapped_column(enum_column(TaskPolicy))
    interview_rounds: Mapped[Optional[int]]

    # Random string used in the public application link
    public_token: Mapped[str] = mapped_column(
        String(40), unique=True, default=_new_public_token
    )

    job_role: Mapped["JobRole"] = relationship(back_populates="rounds")
    stages: Mapped[list["WorkflowStage"]] = relationship(
        back_populates="hiring_round",
        order_by="WorkflowStage.position",
        cascade="all, delete-orphan",
    )


class WorkflowStage(TimestampMixin, Base):
    """One step in a hiring round's pipeline, e.g. 'Trial Task'. Fully configurable."""
    __tablename__ = "workflow_stages"

    id: Mapped[int] = mapped_column(primary_key=True)
    hiring_round_id: Mapped[int] = mapped_column(
        ForeignKey("hiring_rounds.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int]
    stage_type: Mapped[StageType] = mapped_column(
        enum_column(StageType), default=StageType.CUSTOM
    )

    hiring_round: Mapped["HiringRound"] = relationship(back_populates="stages")