
from typing import Optional

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin


class StoredFile(TimestampMixin, Base):
    """Metadata for an uploaded file. The file itself lives in Supabase Storage."""

    __tablename__ = "stored_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    bucket: Mapped[str] = mapped_column(String(100))
    path: Mapped[str] = mapped_column(String(500), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]

    application_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("applications.id"), index=True
    )
    task_submission_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("task_submissions.id"), index=True
    )

    uploaded_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id")
    )  # None = candidate
