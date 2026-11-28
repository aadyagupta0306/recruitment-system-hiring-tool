"""Interviews, offers and contracts across all roles: what's coming up and what needs doing."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import Application, Contract, HiringRound, Interview, InterviewParticipant, Offer, User
from models.enums import ContractStatus, InterviewStatus, OfferStatus
from services import interviews as interview_service
from services import offers as offer_service
from services.clock import IST, now_utc
from services.pipeline import ON_BOARD

TABS = [("upcoming", "Upcoming"), ("waiting", "Waiting for a slot"), ("reschedule", "Reschedule requests"),
        ("wrapup", "To wrap up"), ("offers", "Offers"), ("contracts", "Contracts to finish")]
INTERVIEW_TABS = {"upcoming", "waiting", "reschedule", "wrapup"}
NUDGE_AFTER = timedelta(days=2)          # slots offered this long ago without a pick
FEEDBACK_WITHIN = timedelta(hours=48)    # feedback should be in within this


@dataclass
class Row:
    application: Application
    title: str
    label: str
    link: str
    late: bool = False   # shown in red
    mine: bool = False   # the viewer is on the panel


def _when(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%a %d %b, %I:%M %p")


def _application_options(path):
    return (selectinload(path).selectinload(Application.candidate),
            selectinload(path).selectinload(Application.hiring_round).selectinload(HiringRound.job_role))


def _interviews(db: Session, conditions: list, order) -> list[Interview]:
    query = (select(Interview).join(Interview.application)
             .where(Application.outcome.in_(ON_BOARD), *conditions)
             .options(*_application_options(Interview.application),
                      selectinload(Interview.participants).selectinload(InterviewParticipant.user),
                      selectinload(Interview.feedback))
             .order_by(order))
    return list(db.scalars(query))


def _row(interview: Interview, label: str, user: User | None, late: bool = False) -> Row:
    return Row(interview.application, interview.title or f"Interview {interview.round_number}", label,
               f"/applications/{interview.application_id}#interviews", late,
               user is not None and any(p.user_id == user.id for p in interview.participants))


# ---------- Interview lists ----------

def upcoming(db: Session, user: User | None = None, now: datetime | None = None) -> list[Row]:
    now = now or now_utc()
    today = now.astimezone(IST).date()
    rows = []
    for i in _interviews(db, [Interview.status == InterviewStatus.SCHEDULED, Interview.scheduled_end >= now],
                         Interview.scheduled_start):
        is_today = i.scheduled_start.astimezone(IST).date() == today
        rows.append(_row(i, ("Today · " if is_today else "") + _when(i.scheduled_start), user, late=is_today))
    return rows


def waiting(db: Session, user: User | None = None, now: datetime | None = None) -> list[Row]:
    now = now or now_utc()
    rows = []
    for i in _interviews(db, [Interview.status == InterviewStatus.AWAITING_BOOKING], Interview.updated_at):
        days = (now - i.updated_at).days
        label = "Slots offered today" if days == 0 else f"Slots offered {days} day{'s' if days != 1 else ''} ago"
        rows.append(_row(i, label, user, late=now - i.updated_at > NUDGE_AFTER))
    return rows


def reschedule_requests(db: Session, user: User | None = None, now: datetime | None = None) -> list[Row]:
    return [_row(i, f"“{i.reschedule_note[:80]}”", user, late=True)
            for i in _interviews(db, [Interview.reschedule_note.isnot(None),
                                      Interview.status.in_(interview_service.LIVE)],
                                 Interview.reschedule_requested_at)]


def wrap_up(db: Session, user: User | None = None, now: datetime | None = None) -> list[Row]:
    """Happened but not marked, or completed with feedback still missing."""
    now = now or now_utc()
    rows = []
    for i in _interviews(db, [Interview.status.in_([InterviewStatus.SCHEDULED, InterviewStatus.COMPLETED]),
                              Interview.scheduled_end < now], Interview.scheduled_end):
        if i.status == InterviewStatus.SCHEDULED:
            rows.append(_row(i, f"Not marked yet · was {_when(i.scheduled_start)}", user, late=True))
            continue
        given = {f.interviewer_id for f in i.feedback}
        missing = [p.user.full_name for p in i.participants if p.user_id not in given]
        if missing:
            rows.append(_row(i, "Feedback missing: " + ", ".join(missing), user,
                             late=now - i.scheduled_end > FEEDBACK_WITHIN))
    return rows


# ---------- Offers and contracts ----------

OFFER_LABELS = {
    OfferStatus.PREPARING: "Draft",
    OfferStatus.AWAITING_APPROVAL: "Waiting for approval",
    OfferStatus.APPROVED: "Approved, not sent",
    OfferStatus.SENT: "Sent",
}


def offers(db: Session, user: User | None = None, now: datetime | None = None) -> list[Row]:
    now = now or now_utc()
    query = (select(Offer).join(Offer.application)
             .where(Offer.status.in_(offer_service.LIVE), Application.outcome.in_(ON_BOARD))
             .options(*_application_options(Offer.application)).order_by(Offer.id))
    rows = []
    for o in db.scalars(query):
        label, late = OFFER_LABELS[o.status], o.status in (OfferStatus.AWAITING_APPROVAL, OfferStatus.APPROVED)
        if o.status == OfferStatus.SENT and o.response_deadline:
            late = o.response_deadline < now
            label = f"Sent · reply by {_when(o.response_deadline)}" + (" (passed)" if late else "")
        rows.append(Row(o.application, o.compensation or "Offer", label, f"/applications/{o.application_id}#offer", late))
    return rows


def contracts(db: Session, user: User | None = None, now: datetime | None = None) -> list[Row]:
    query = (select(Contract).join(Contract.offer)
             .where(Offer.status == OfferStatus.ACCEPTED,
                    Contract.status.in_([ContractStatus.NOT_PREPARED, ContractStatus.PENDING_SIGNATURE]))
             .options(selectinload(Contract.offer).selectinload(Offer.application).selectinload(Application.candidate),
                      selectinload(Contract.offer).selectinload(Offer.application)
                      .selectinload(Application.hiring_round).selectinload(HiringRound.job_role))
             .order_by(Contract.id))
    rows = []
    for c in db.scalars(query):
        sent = c.status == ContractStatus.PENDING_SIGNATURE
        rows.append(Row(c.offer.application, "Contract",
                        "Sent for signature" if sent else "Not sent yet",
                        f"/applications/{c.offer.application_id}#contract", late=not sent))
    return rows


# ---------- All lists, and dashboard counts ----------

LISTS = {"upcoming": upcoming, "waiting": waiting, "reschedule": reschedule_requests,
         "wrapup": wrap_up, "offers": offers, "contracts": contracts}


def all_lists(db: Session, user: User | None = None, now: datetime | None = None) -> dict[str, list[Row]]:
    now = now or now_utc()
    return {key: build(db, user, now) for key, build in LISTS.items()}


def count_this_week(db: Session, now: datetime | None = None) -> int:
    now = now or now_utc()
    return db.scalar(select(func.count(Interview.id)).join(Interview.application).where(
        Application.outcome.in_(ON_BOARD), Interview.status == InterviewStatus.SCHEDULED,
        Interview.scheduled_start >= now, Interview.scheduled_start < now + timedelta(days=7))) or 0


def count_offers_waiting(db: Session) -> int:
    return db.scalar(select(func.count(Offer.id)).where(Offer.status == OfferStatus.AWAITING_APPROVAL)) or 0