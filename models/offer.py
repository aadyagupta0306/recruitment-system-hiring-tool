
from datetime import date, datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    CheckConstraint, Date, DateTime, ForeignKey, Index, String, Text, func, text
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, enum_column
from models.enums import ContractStatus, OfferStatus

if TYPE_CHECKING:
    from models.candidate import Application
    from models.file import StoredFile
    from models.user import User


class Offer(TimestampMixin, Base):
    """Created when a candidate is selected. Tracks the offer through to acceptance."""
    __tablename__ = "offers"
    __table_args__ = (
        # Only one live offer per application (a new one is allowed after decline/withdrawal)
        Index(
            "uq_offers_one_active_per_application",
            "application_id",
            unique=True,
            postgresql_where=text(
                "status IN ('preparing', 'awaiting_approval', 'approved', 'sent', 'accepted')"
            ),
        ),
        # An offer cannot move past approval without an approver recorded
        CheckConstraint(
            "status IN ('preparing', 'awaiting_approval', 'withdrawn') OR offer_approved_by_id IS NOT NULL",
            name="offer_needs_approval",
        ),
        CheckConstraint(
            "status NOT IN ('accepted', 'declined') OR responded_at IS NOT NULL",
            name="response_needs_timestamp",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[OfferStatus] = mapped_column(
        enum_column(OfferStatus), default=OfferStatus.PREPARING, index=True
    )

    # Selection: one approval (Hiring Director OR role cofounder) — required
    selection_approved_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    selection_approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Offer email approval (Hiring Director — enforced in the service layer)
    offer_approved_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    offer_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    compensation: Mapped[Optional[str]] = mapped_column(String(150))
    start_date: Mapped[Optional[date]] = mapped_column(Date)
    terms: Mapped[Optional[str]] = mapped_column(Text)
    response_deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # The unsigned contract PDF sent along with the offer email (optional)
    contract_file_id: Mapped[Optional[int]] = mapped_column(ForeignKey("stored_files.id"))

    application: Mapped["Application"] = relationship()
    selection_approved_by: Mapped["User"] = relationship(
        foreign_keys="Offer.selection_approved_by_id"
    )
    offer_approved_by: Mapped[Optional["User"]] = relationship(
        foreign_keys="Offer.offer_approved_by_id"
    )
    contract_file: Mapped[Optional["StoredFile"]] = relationship(
        foreign_keys="Offer.contract_file_id"
    )
    contract: Mapped[Optional["Contract"]] = relationship(
        back_populates="offer", cascade="all, delete-orphan"
    )


class Contract(TimestampMixin, Base):
    """Lightweight contract tracking, separate from the offer outcome."""
    __tablename__ = "contracts"
    __table_args__ = (
        CheckConstraint("status <> 'signed' OR signed_at IS NOT NULL", name="signed_needs_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int] = mapped_column(ForeignKey("offers.id", ondelete="CASCADE"), unique=True)
    status: Mapped[ContractStatus] = mapped_column(
        enum_column(ContractStatus), default=ContractStatus.NOT_PREPARED
    )
    signed_file_id: Mapped[Optional[int]] = mapped_column(ForeignKey("stored_files.id"))
    sent_for_signature_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notes: Mapped[Optional[str]] = mapped_column(Text)

    offer: Mapped["Offer"] = relationship(back_populates="contract")
    signed_file: Mapped[Optional["StoredFile"]] = relationship()
