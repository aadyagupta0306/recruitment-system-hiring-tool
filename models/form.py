from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import FormVersionStatus, QuestionType, SystemField

if TYPE_CHECKING:
    from models.role import HiringRound
    from models.user import User


class Form(TimestampMixin, Base):
    """The application form for one hiring round. Its questions live in versions."""
    __tablename__ = "forms"

    id: Mapped[int] = mapped_column(primary_key=True)
    hiring_round_id: Mapped[int] = mapped_column(ForeignKey("hiring_rounds.id"), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    intro_text: Mapped[Optional[str]] = mapped_column(Text)

    hiring_round: Mapped["HiringRound"] = relationship()
    versions: Mapped[list["FormVersion"]] = relationship(
        back_populates="form", order_by="FormVersion.version_number"
    )


class FormVersion(TimestampMixin, Base):
    """A snapshot of a form's questions. Once published, it is never edited."""
    __tablename__ = "form_versions"
    __table_args__ = (
        UniqueConstraint("form_id", "version_number"),
        # Database-level guarantee: only one published version per form
        Index(
            "uq_form_versions_one_published",
            "form_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    form_id: Mapped[int] = mapped_column(ForeignKey("forms.id"), index=True)
    version_number: Mapped[int]
    status: Mapped[FormVersionStatus] = mapped_column(
        enum_column(FormVersionStatus), default=FormVersionStatus.DRAFT
    )
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    published_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))

    form: Mapped["Form"] = relationship(back_populates="versions")
    published_by: Mapped[Optional["User"]] = relationship()
    questions: Mapped[list["Question"]] = relationship(
        back_populates="form_version",
        order_by="Question.position",
        cascade="all, delete-orphan",
    )


class Question(TimestampMixin, Base):
    """One question inside a form version."""
    __tablename__ = "questions"
    __table_args__ = (UniqueConstraint("form_version_id", "system_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    form_version_id: Mapped[int] = mapped_column(
        ForeignKey("form_versions.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    question_type: Mapped[QuestionType] = mapped_column(enum_column(QuestionType))
    label: Mapped[str] = mapped_column(String(500))
    help_text: Mapped[Optional[str]] = mapped_column(Text)
    is_required: Mapped[bool] = mapped_column(default=False)
    # Choices for multiple choice / checkboxes / dropdown, e.g. ["Instagram", "LinkedIn"]
    options: Mapped[Optional[Any]] = mapped_column(JSONB)
    # Extra rules, e.g. {"max_size_mb": 10, "allowed_types": ["pdf"]}
    settings: Mapped[Optional[Any]] = mapped_column(JSONB)
    # Set only on mandatory system questions (email, CV, etc.)
    system_key: Mapped[Optional[SystemField]] = mapped_column(enum_column(SystemField))

    form_version: Mapped["FormVersion"] = relationship(back_populates="questions")