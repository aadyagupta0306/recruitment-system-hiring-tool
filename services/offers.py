"""Selecting a candidate, preparing the offer, the Hiring Director's approval, sending it, and their answer."""
import re

from services import storage
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Application, Contract, EmailMessage, Interview, Notification, Offer, StageChange, User
from models.enums import (ApplicationOutcome, ContractStatus, EmailStatus, InterviewStatus, OfferStatus,
                          StageType)
from services import applications as application_service
from services import pipeline
from services import tasks as task_service
from services import alerts
from services.audit import record
from services.clock import IST, now_utc
from services.email_templates import TemplateError, render

S = OfferStatus
LIVE = (S.PREPARING, S.AWAITING_APPROVAL, S.APPROVED, S.SENT)
EDITABLE = (S.PREPARING, S.AWAITING_APPROVAL)
MAX_REPLY_DAYS = 60

OFFER_KEY = "offer_letter"
DEFAULT_SUBJECT = "Your offer from BEING. for the {{role_title}} role"
DEFAULT_BODY = (
    "Hi {{candidate_name}},\n\n"
    "We're delighted to offer you the {{role_title}} role at BEING.\n\n"
    "Pay: {{compensation}}\n"
    "Start date: {{start_date}}\n\n"
    "{{terms}}\n\n"
    "{{contract_line}}\n\n"
    "Please reply to this email by {{response_deadline}} to let us know if you accept.\n\n"
    "Team BEING."
)
CONTRACT_LINE = ("Your contract is attached to this email. Please read it, sign it and send it back "
                 "by replying to this email.")
MAX_CONTRACT_BYTES = 10 * 1024 * 1024

class OfferError(ValueError):
    """Something about an offer that isn't allowed, with a message for the founder."""


class OfferValidationError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("The offer has errors.")
        self.errors = errors


# ---------- Small helpers ----------

def can_decide(user: User, application: Application) -> bool:
    """The Hiring Director, or the founder who owns this job role."""
    return user.is_hiring_director or application.hiring_round.job_role.owner_id == user.id


def _require_director(actor: User) -> None:
    if not actor.is_hiring_director:
        raise OfferError("Only the Hiring Director can do this.")


def offers_for(db: Session, application: Application) -> list[Offer]:
    """Newest first."""
    return list(db.scalars(select(Offer).where(Offer.application_id == application.id).order_by(Offer.id.desc())))


def current_offer(db: Session, application: Application) -> Offer | None:
    offers = offers_for(db, application)
    return offers[0] if offers else None


def _has_completed_interview(db: Session, application: Application) -> bool:
    return db.scalar(select(Interview.id).where(Interview.application_id == application.id,
                                                Interview.status == InterviewStatus.COMPLETED).limit(1)) is not None


def _is_complete(offer: Offer) -> bool:
    return bool(offer.compensation and offer.start_date and offer.response_deadline)


def _tell(db: Session, users, *, actor: User | None, kind: str, title: str, body: str, application: Application):
    for person in users:
        if actor is None or person.id != actor.id:
            db.add(Notification(user_id=person.id, kind=kind, title=title, body=body,
                                link=f"/applications/{application.id}#offer"))


def _directors(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.is_hiring_director.is_(True), User.is_active.is_(True))))


def _everyone(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.is_active.is_(True))))


def _role(application: Application) -> str:
    return application.hiring_round.job_role.title


# ---------- The offer text ----------

def _values(offer: Offer) -> dict:
    application = offer.application
    return {
        "candidate_name": application.candidate.full_name.split()[0],
        "role_title": _role(application),
        "compensation": offer.compensation or "",
        "start_date": f"{offer.start_date:%d %B %Y}" if offer.start_date else "",
        "terms": offer.terms or "",
        "response_deadline": task_service.ist_label(offer.response_deadline) if offer.response_deadline else "",
        "company_name": "BEING.",
        "contract_line": CONTRACT_LINE if offer.contract_file_id else "",
    }


def offer_text(db: Session, offer: Offer) -> tuple[str, str]:
    """(subject, body) using the role's or default 'offer_letter' template, if one is set up in Phase 7."""
    values = _values(offer)
    template = task_service._template(db, OFFER_KEY, offer.application.hiring_round.job_role_id)
    try:
        subject = render(template.subject if template else DEFAULT_SUBJECT, values)
        body = render(template.body if template else DEFAULT_BODY, values)
    except TemplateError:
        subject, body = render(DEFAULT_SUBJECT, values), render(DEFAULT_BODY, values)
    return subject, re.sub(r"\n{3,}", "\n\n", body).strip() + "\n"


# ---------- Reading the form ----------

@dataclass
class OfferInput:
    compensation: str = ""
    start_date: str = ""
    response_deadline: str = ""
    terms: str = ""

    @classmethod
    def from_form(cls, form) -> "OfferInput":
        def one(name):
            value = form.get(name)
            return value.strip() if isinstance(value, str) else ""
        return cls(one("compensation"), one("start_date"), one("response_deadline"), one("terms"))

    @classmethod
    def from_offer(cls, offer: Offer) -> "OfferInput":
        deadline = offer.response_deadline.astimezone(IST).strftime("%Y-%m-%dT%H:%M") if offer.response_deadline else ""
        return cls(offer.compensation or "", offer.start_date.isoformat() if offer.start_date else "",
                   deadline, offer.terms or "")

def contract_pdf_problem(upload) -> str | None:
    if storage.extension_of(upload.filename) != "pdf":
        return "The contract must be a PDF. In Google Docs: File, Download, PDF document."
    upload.file.seek(0, 2)
    size = upload.file.tell()
    upload.file.seek(0)
    if size == 0:
        return "That PDF is empty."
    if size > MAX_CONTRACT_BYTES:
        return "The contract PDF must be under 10 MB."
    head = upload.file.read(8)
    upload.file.seek(0)
    if not storage.looks_like("pdf", head):
        return "That file is not a real PDF."
    return None

def validate(data: OfferInput, now: datetime):
    """Returns (errors, start date, reply-by deadline)."""
    errors: dict[str, str] = {}
    if not data.compensation:
        errors["compensation"] = "Write the pay, e.g. ₹15,000 per month or ₹800 per reel."
    elif len(data.compensation) > 150:
        errors["compensation"] = "Keep the pay under 150 characters. Put details in the terms."

    start = None
    try:
        start = date.fromisoformat(data.start_date)
        if start < now.astimezone(IST).date():
            errors["start_date"] = "The start date cannot be in the past."
            start = None
    except ValueError:
        errors["start_date"] = "Choose the start date."

    deadline = None
    try:
        deadline = datetime.strptime(data.response_deadline, "%Y-%m-%dT%H:%M").replace(tzinfo=IST).astimezone(timezone.utc)
        if deadline <= now + timedelta(hours=1):
            errors["response_deadline"] = "The reply-by time must be at least an hour from now."
        elif deadline > now + timedelta(days=MAX_REPLY_DAYS):
            errors["response_deadline"] = f"The reply-by time must be within {MAX_REPLY_DAYS} days."
    except ValueError:
        errors["response_deadline"] = "Choose the reply-by date and time."

    if len(data.terms) > 5000:
        errors["terms"] = "Keep the terms under 5,000 characters."
    return errors, start, deadline


# ---------- Actions ----------

def select_candidate(db: Session, application: Application, actor: User, note: str | None = None) -> Offer:
    if not can_decide(actor, application):
        raise OfferError("Only the Hiring Director or the founder who owns this role can select someone.")
    if application.outcome != ApplicationOutcome.ACTIVE:
        raise OfferError(f"{application.candidate.full_name} is not active, so they cannot be selected.")
    if not _has_completed_interview(db, application) and not (note or "").strip():
        raise OfferError("No interview is recorded in the RMS, so add a short note on how you assessed them "
                         "(e.g. Spoke on call on 2 Dec).")
    latest = current_offer(db, application)
    if latest and latest.status in (*LIVE, S.ACCEPTED):
        raise OfferError("There is already an offer in progress for this application.")

    note = (note or "").strip()[:500] or None
    offer = Offer(application_id=application.id, status=S.PREPARING, selection_approved_by_id=actor.id,
                  selection_approved_at=now_utc())
    db.add(offer)
    db.flush()

    stage = next((s for s in pipeline.ordered_stages(application.hiring_round)
                  if s.stage_type == StageType.DECISION), None)
    if stage is not None and (application.current_stage is None or application.current_stage.position < stage.position):
        pipeline.move_to_stage(db, application, stage, actor, reason=f"Selected: {note}" if note else "Selected",
                               save_as_note=bool(note))
    elif note:
        application_service.set_note(db, application, f"Selected: {note}", actor)

    _tell(db, _everyone(db), actor=actor, kind="candidate_selected", application=application,
          title=f"Selected: {application.candidate.full_name}", body=f"{_role(application)} · offer being prepared")
    record(db, actor=actor, action="offer.selected", entity_type="offer", entity_id=offer.id, note=note)
    db.flush()
    return offer


def save_terms(db: Session, offer: Offer, actor: User, data: OfferInput, now: datetime | None = None, *,
               contract_pdf=None, remove_contract: bool = False) -> None:
    now = now or now_utc()
    if offer.status not in EDITABLE:
        raise OfferError("This offer cannot be edited now. The Hiring Director can move it back to draft.")
    errors, start, deadline = validate(data, now)
    if contract_pdf is not None and (problem := contract_pdf_problem(contract_pdf)):
        errors["contract_pdf"] = problem
    if errors:
        raise OfferValidationError(errors)

    offer.compensation = data.compensation
    offer.start_date = start
    offer.response_deadline = deadline
    offer.terms = data.terms or None
    if remove_contract:
        offer.contract_file = None
    if contract_pdf is not None:
        application = offer.application
        stored = storage.save_upload(db, contract_pdf, folder=f"offers/application-{application.id}", uploaded_by=actor)
        stored.application_id = application.id
        offer.contract_file = stored
    record(db, actor=actor, action="offer.terms_saved", entity_type="offer", entity_id=offer.id,
           after={"compensation": offer.compensation, "start_date": start.isoformat(),
                  "contract_attached": offer.contract_file is not None})
    db.flush()


def submit(db: Session, offer: Offer, actor: User) -> None:
    if offer.status != S.PREPARING:
        raise OfferError("Only a draft offer can be sent for approval.")
    if not _is_complete(offer):
        raise OfferError("Fill in the offer details first.")
    offer.status = S.AWAITING_APPROVAL
    application = offer.application
    _tell(db, _directors(db), actor=actor, kind="offer_approval", application=application,
          title=f"Offer waiting for approval: {application.candidate.full_name}",
          body=f"{_role(application)} · {offer.compensation}")
    record(db, actor=actor, action="offer.submitted", entity_type="offer", entity_id=offer.id)
    db.flush()


def approve(db: Session, offer: Offer, actor: User, now: datetime | None = None) -> None:
    now = now or now_utc()
    _require_director(actor)
    if offer.status not in EDITABLE:
        raise OfferError("Only a draft or an offer waiting for approval can be approved.")
    if not _is_complete(offer):
        raise OfferError("Fill in the offer details first.")
    if offer.response_deadline <= now:
        raise OfferError("The reply-by time has passed. Edit the offer first.")
    offer.status = S.APPROVED
    offer.offer_approved_by_id = actor.id
    offer.offer_approved_at = now
    application = offer.application
    _tell(db, [offer.selection_approved_by], actor=actor, kind="offer_approved", application=application,
          title=f"Offer approved: {application.candidate.full_name}", body="It can now be sent.")
    record(db, actor=actor, action="offer.approved", entity_type="offer", entity_id=offer.id)
    db.flush()


def back_to_draft(db: Session, offer: Offer, actor: User) -> None:
    _require_director(actor)
    if offer.status not in (S.AWAITING_APPROVAL, S.APPROVED):
        raise OfferError("Only an offer waiting for approval or approved (not yet sent) can go back to draft.")
    offer.status = S.PREPARING
    offer.offer_approved_by_id = None
    offer.offer_approved_at = None
    record(db, actor=actor, action="offer.back_to_draft", entity_type="offer", entity_id=offer.id)
    db.flush()


def send(db: Session, offer: Offer, actor: User, now: datetime | None = None) -> None:
    now = now or now_utc()
    if not can_decide(actor, offer.application):
        raise OfferError("Only the Hiring Director or the role owner can send the offer.")
    if offer.status != S.APPROVED:
        raise OfferError("Only an approved offer can be sent.")
    subject, body = offer_text(db, offer)
    application = offer.application
    db.add(EmailMessage(application=application, template_key=OFFER_KEY, to_email=application.candidate.email,
                        subject=subject, body=body, attachment_file_ids=[offer.contract_file_id] if offer.contract_file_id else None, 
                        status=EmailStatus.APPROVED, requires_approval=True,
                        approved_by_id=offer.offer_approved_by_id, approved_at=offer.offer_approved_at,
                        idempotency_key=f"{OFFER_KEY}:offer:{offer.id}", created_by_id=actor.id))
    offer.status = S.SENT
    offer.sent_at = now
    record(db, actor=actor, action="offer.sent", entity_type="offer", entity_id=offer.id)
    db.flush()


def respond(db: Session, offer: Offer, actor: User, *, accepted: bool, note: str | None = None,
            now: datetime | None = None) -> None:
    """Record the candidate's answer. Accepted = Hired."""
    now = now or now_utc()
    application = offer.application
    if not can_decide(actor, application):
        raise OfferError("Only the Hiring Director or the role owner can record the answer.")
    if offer.status != S.SENT:
        raise OfferError("Only a sent offer can be accepted or declined.")
    note = (note or "").strip()[:500] or None
    name = application.candidate.full_name
    offer.responded_at = now

    if accepted:
        if application.outcome not in pipeline.ON_BOARD:
            raise OfferError(f"{name} is not active or on hold, so they cannot be marked hired.")
        offer.status = S.ACCEPTED
        old = application.outcome
        application.outcome = ApplicationOutcome.HIRED
        db.add(StageChange(application=application, from_stage_id=application.current_stage_id,
                           to_stage_id=application.current_stage_id, from_outcome=old,
                           to_outcome=ApplicationOutcome.HIRED, changed_by_id=actor.id,
                           reason=note or "Offer accepted"))
        if offer.contract is None:
            sent_with_offer = offer.contract_file_id is not None
            db.add(Contract(offer=offer,
                            status=ContractStatus.PENDING_SIGNATURE if sent_with_offer else ContractStatus.NOT_PREPARED,
                            sent_for_signature_at=offer.sent_at if sent_with_offer else None,
                            notes="Sent with the offer email" if sent_with_offer else None))
        _tell(db, _everyone(db), actor=actor, kind="hired", application=application,
              title=f"Hired: {name} 🎉", body=f"{_role(application)} · starts {offer.start_date:%d %b %Y}")
        db.flush()  # so the new contract record is there for the alert
        alerts.hired(db, offer)
    else:
        offer.status = S.DECLINED
        if note:
            application_service.set_note(db, application, f"Offer declined: {note}", actor)
        _tell(db, _everyone(db), actor=actor, kind="offer_declined", application=application,
              title=f"Offer declined: {name}", body=_role(application))
    record(db, actor=actor, action="offer.accepted" if accepted else "offer.declined", entity_type="offer",
           entity_id=offer.id, note=note)
    db.flush()


def withdraw(db: Session, offer: Offer, actor: User, reason: str | None) -> None:
    _require_director(actor)
    if offer.status not in LIVE:
        raise OfferError("This offer can no longer be withdrawn.")
    reason = (reason or "").strip()[:1000]
    if not reason:
        raise OfferError("Say why the offer is being withdrawn.")
    offer.status = S.WITHDRAWN
    for email in db.scalars(select(EmailMessage).where(EmailMessage.idempotency_key == f"{OFFER_KEY}:offer:{offer.id}")):
        if email.status in (EmailStatus.DRAFT, EmailStatus.AWAITING_APPROVAL, EmailStatus.APPROVED):
            email.status = EmailStatus.CANCELLED  # never sent, so never will be
    record(db, actor=actor, action="offer.withdrawn", entity_type="offer", entity_id=offer.id, note=reason)
    db.flush()


# ---------- The card on the application page ----------

@dataclass
class OfferCard:
    offer: Offer | None
    earlier: list[Offer] = field(default_factory=list)
    can_select: bool = False
    hint: str | None = None
    can_decide: bool = False
    is_director: bool = False
    subject: str | None = None
    body: str | None = None
    deadline_passed: bool = False
    needs_note: bool = False  # no interview recorded, so a note is required when selecting


def card(db: Session, application: Application, user: User, now: datetime | None = None) -> OfferCard:
    now = now or now_utc()
    offers = offers_for(db, application)
    current = offers[0] if offers and offers[0].status in (*LIVE, S.ACCEPTED) else None
    result = OfferCard(offer=current, earlier=[o for o in offers if o is not current],
                       can_decide=can_decide(user, application), is_director=user.is_hiring_director)
    if current is None and application.outcome == ApplicationOutcome.ACTIVE:
        if not result.can_decide:
            result.hint = "Only the Hiring Director or the founder who owns this role can select someone."
        else:
            result.can_select = True
            result.needs_note = not _has_completed_interview(db, application)
    if current and current.status in (S.APPROVED, S.SENT):
        result.subject, result.body = offer_text(db, current)
    result.deadline_passed = bool(current and current.status == S.SENT and current.response_deadline
                                  and current.response_deadline < now)
    return result