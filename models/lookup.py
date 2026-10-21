from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, TimestampMixin, enum_column
from models.enums import LookupCategory


class LookupOption(TimestampMixin, Base):
    """Editable dropdown options: rejection reasons, application sources, etc."""
    __tablename__ = "lookup_options"
    __table_args__ = (UniqueConstraint("category", "label"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[LookupCategory] = mapped_column(enum_column(LookupCategory), index=True)
    label: Mapped[str] = mapped_column(String(120))
    position: Mapped[int] = mapped_column(default=0)
    is_active: Mapped[bool] = mapped_column(default=True)