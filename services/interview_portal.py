"""The candidate's side of an interview: pick a slot, see the details, ask to reschedule once."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Interview, Notification, User
from models.enums import InterviewStatus
from services import interviews as interview_service
from services.audit import record
from services.clock import now_utc
from services.pipeline import ON_BOARD

BOOK_AHEAD = timedelta(minutes=30)       # slots closer than this are hidden
RESCHEDULE_NOTICE = timedelta(hours=2)   # no reschedule requests later than this before the interview

PICK, SCHEDULED, DONE, INACTIVE = "pick", "scheduled", "done", "inactive"


class BookingError(Exception):
    """Something the candidate can't do right now, with a message for them."""


def find(db: Session, token: str) -> Interview | None:
    if not token or len(token) > 40:
        return None
    return db.scalar(select(Interview).where(Interview.booking_token == token))


def state_of(interview: Interview, now: datetime) -> str:
    if interview.status == InterviewStatus.CANCELLED or interview.application.outcome not in ON_BOARD:
        return INACTIVE
    if interview.status == InterviewStatus.AWAITING_BOOKING:
        return PICK
    if interview.status == InterviewStatus.SCHEDULED and interview.scheduled_end > now:
        return SCHEDULED
    return DONE


def open_slots(interview: Interview, now: datetime) -> list[datetime]:
    return [s for s in interview_service.slot_times(interview) if s >= now + BOOK_AHEAD]


def can_reschedule(interview: Interview, now: datetime) -> bool:
    state = state_of(interview, now)
    if state not in (PICK, SCHEDULED) or interview.reschedule_count >= 1:
        return False
    return state == PICK or interview.scheduled_start - now >= RESCHEDULE_NOTICE


def calendar_link(interview: Interview) -> str:
    """An 'Add to Google Calendar' link for the candidate."""
    fmt = "%Y%m%dT%H%M%SZ"
    start = interview.scheduled_start.astimezone(timezone.utc)
    end = interview.scheduled_end.astimezone(timezone.utc)
    return "https://calendar.google.com/calendar/render?" + urlencode({
        "action": "TEMPLATE",
        "text": f"{interview.title or 'Interview'} · BEING.",
        "dates": f"{start:{fmt}}/{end:{fmt}}",
        "details": f"Meeting link: {interview.meeting_link or 'to be shared before the interview'}",
    })


def _tell_team(db: Session, interview: Interview, *, kind: str, title: str, body: str) -> None:
    """Notify the panel and the Hiring Director."""
    people = {p.user_id for p in interview.participants}
    people |= set(db.scalars(select(User.id).where(User.is_hiring_director.is_(True), User.is_active.is_(True))))
    link = f"/applications/{interview.application_id}#interviews"
    for user_id in people:
        db.add(Notification(user_id=user_id, kind=kind, title=title, body=body, link=link))


def book_slot(db: Session, interview: Interview, slot_value: str, *, base_url: str,
              now: datetime | None = None) -> None:
    now = now or now_utc()
    db.flush()
    db.refresh(interview, with_for_update=True)  # lock the row: two clicks can't both book
    if state_of(interview, now) != PICK:
        raise BookingError("This interview can no longer be booked from this page.")
    chosen = next((s for s in open_slots(interview, now) if s.isoformat() == slot_value), None)
    if chosen is None:
        raise BookingError("That time is no longer available. Please choose another one.")

    interview.status = InterviewStatus.SCHEDULED
    interview.scheduled_start = chosen
    interview.scheduled_end = chosen + timedelta(minutes=interview.duration_minutes)
    interview.reschedule_note = None
    interview_service.announce_time(db, interview, base_url=base_url, actor=None, now=now)
    interview_service.schedule_reminders(db, interview, now)
    name = interview.application.candidate.full_name
    _tell_team(db, interview, kind="interview_booked", title=f"Interview booked: {name}",
               body=f"{interview.title} · {interview_service.ist_label(chosen)}")
    record(db, actor=None, action="interview.booked", entity_type="interview", entity_id=interview.id,
           after={"start": chosen.isoformat()})
    db.flush()


def request_reschedule(db: Session, interview: Interview, message: str | None,
                       now: datetime | None = None) -> None:
    now = now or now_utc()
    db.flush()
    db.refresh(interview, with_for_update=True)
    message = (message or "").strip()
    if interview.reschedule_count >= 1:
        raise BookingError("You have already asked to reschedule once. Please contact the BEING. team directly.")
    if not can_reschedule(interview, now):
        raise BookingError("This interview can no longer be rescheduled from this page. Please contact the BEING. team.")
    if len(message) < 10:
        raise BookingError("Please tell us when you are free, so we can offer new times.")

    interview.reschedule_count += 1
    interview.reschedule_note = message[:1000]
    interview.reschedule_requested_at = now
    name = interview.application.candidate.full_name
    _tell_team(db, interview, kind="interview_reschedule_requested", title=f"Reschedule requested: {name}",
               body=f"{interview.title} · “{message[:120]}”")
    record(db, actor=None, action="interview.reschedule_requested", entity_type="interview",
           entity_id=interview.id, note=message[:500])
    db.flush()