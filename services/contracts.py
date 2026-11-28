"""Tracking each hire's contract: sent for signature, signed (with the PDF), or not needed."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Application, Contract, Notification, Offer, User
from models.enums import ContractStatus, OfferStatus
from services import offers as offer_service
from services import storage
from services.audit import record
from services.clock import now_utc

C = ContractStatus
MAX_PDF_BYTES = 15 * 1024 * 1024
LABELS = {
    C.NOT_PREPARED: ("Not prepared", "bg-warn-soft text-warn"),
    C.PENDING_SIGNATURE: ("Sent for signature", "bg-info-soft text-info"),
    C.SIGNED: ("Signed", "bg-ok-soft text-ok"),
    C.NOT_APPLICABLE: ("Not needed", "bg-canvas text-muted"),
    C.CANCELLED: ("Cancelled", "bg-canvas text-muted"),
}


class ContractError(ValueError):
    """Something about a contract that isn't allowed, with a message for the founder."""


# ---------- Small helpers ----------

def contract_for(db: Session, application: Application) -> Contract | None:
    """The contract of this application's accepted offer, if there is one."""
    return db.scalar(select(Contract).join(Contract.offer)
                     .where(Offer.application_id == application.id, Offer.status == OfferStatus.ACCEPTED)
                     .order_by(Contract.id.desc()).limit(1))


def _check_allowed(contract: Contract, actor: User) -> None:
    if not offer_service.can_decide(actor, contract.offer.application):
        raise ContractError("Only the Hiring Director or the founder who owns this role can change the contract.")


def _pdf_problem(upload) -> str | None:
    if upload is None:
        return "Choose the signed contract PDF."
    if storage.extension_of(upload.filename) != "pdf":
        return "Upload the signed contract as a PDF."
    upload.file.seek(0, 2)
    size = upload.file.tell()
    upload.file.seek(0)
    if size == 0:
        return "That PDF is empty."
    if size > MAX_PDF_BYTES:
        return "The PDF must be under 15 MB."
    head = upload.file.read(8)
    upload.file.seek(0)
    if not storage.looks_like("pdf", head):
        return "That file is not a real PDF."
    return None


# ---------- Actions ----------

def mark_sent(db: Session, contract: Contract, actor: User, note: str | None = None,
              now: datetime | None = None) -> None:
    _check_allowed(contract, actor)
    if contract.status != C.NOT_PREPARED:
        raise ContractError("Only a contract that hasn't been sent yet can be marked as sent.")
    contract.status = C.PENDING_SIGNATURE
    contract.sent_for_signature_at = now or now_utc()
    note = (note or "").strip()[:1000]
    if note:
        contract.notes = note
    record(db, actor=actor, action="contract.sent", entity_type="contract", entity_id=contract.id, note=note or None)
    db.flush()


def mark_signed(db: Session, contract: Contract, actor: User, upload, now: datetime | None = None) -> None:
    """Store the signed PDF and mark the contract signed (or replace the PDF of a signed one)."""
    _check_allowed(contract, actor)
    if contract.status not in (C.NOT_PREPARED, C.PENDING_SIGNATURE, C.SIGNED):
        raise ContractError("This contract is marked not needed. Undo that first.")
    if problem := _pdf_problem(upload):
        raise ContractError(problem)

    application = contract.offer.application
    stored = storage.save_upload(db, upload, folder=f"contracts/application-{application.id}", uploaded_by=actor)
    stored.application_id = application.id
    replacing = contract.status == C.SIGNED
    contract.signed_file = stored
    contract.status = C.SIGNED
    if not replacing:
        contract.signed_at = now or now_utc()
        for person in db.scalars(select(User).where(User.is_active.is_(True))):
            if person.id != actor.id:
                db.add(Notification(user_id=person.id, kind="contract_signed",
                                    title=f"Contract signed: {application.candidate.full_name}",
                                    body=application.hiring_round.job_role.title,
                                    link=f"/applications/{application.id}#contract"))
    record(db, actor=actor, action="contract.file_replaced" if replacing else "contract.signed",
           entity_type="contract", entity_id=contract.id, note=stored.original_filename)
    db.flush()


def not_needed(db: Session, contract: Contract, actor: User, reason: str | None) -> None:
    _check_allowed(contract, actor)
    if contract.status not in (C.NOT_PREPARED, C.PENDING_SIGNATURE):
        raise ContractError("Only a contract that isn't signed yet can be marked not needed.")
    reason = (reason or "").strip()[:1000]
    if not reason:
        raise ContractError("Say why a contract isn't needed.")
    contract.status = C.NOT_APPLICABLE
    contract.notes = reason
    record(db, actor=actor, action="contract.not_needed", entity_type="contract", entity_id=contract.id, note=reason)
    db.flush()


def reopen(db: Session, contract: Contract, actor: User) -> None:
    if not actor.is_hiring_director:
        raise ContractError("Only the Hiring Director can undo this.")
    if contract.status != C.NOT_APPLICABLE:
        raise ContractError("Only a contract marked not needed can be reopened.")
    contract.status = C.NOT_PREPARED
    record(db, actor=actor, action="contract.reopened", entity_type="contract", entity_id=contract.id)
    db.flush()


def save_notes(db: Session, contract: Contract, actor: User, notes: str | None) -> None:
    _check_allowed(contract, actor)
    notes = (notes or "").strip()
    if len(notes) > 2000:
        raise ContractError("Keep the notes under 2,000 characters.")
    contract.notes = notes or None
    record(db, actor=actor, action="contract.notes_saved", entity_type="contract", entity_id=contract.id)
    db.flush()


# ---------- The card on the application page ----------

@dataclass
class ContractCard:
    contract: Contract | None
    can_edit: bool = False
    is_director: bool = False
    label: tuple[str, str] | None = None


def card(db: Session, application: Application, user: User) -> ContractCard:
    contract = contract_for(db, application)
    if contract is None:
        return ContractCard(None)
    return ContractCard(contract, can_edit=offer_service.can_decide(user, application),
                        is_director=user.is_hiring_director, label=LABELS[contract.status])