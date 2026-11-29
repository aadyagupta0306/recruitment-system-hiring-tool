
"""Setting up interviews: offering slots or fixing a time, the panel, reminders and emails."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from models import (Application, EmailMessage, Interview, InterviewFeedback, InterviewParticipant, Notification,
                    ScheduledJob, User)
from models.enums import (ApplicationOutcome, EmailStatus, InterviewRecommendation, InterviewStatus, JobStatus,
                          JobType, StageType)
from services import candidates as candidate_service
from services import google_calendar as calendar_service
from services import pipeline
from services import tasks as task_service
from services.audit import record
from services.clock import IST, now_utc
from services.email_templates import TemplateError, render


DURATIONS = (30, 45, 60, 90)
MIN_SLOTS, MAX_SLOTS = 2, 5
MIN_NOTICE = timedelta(hours=1)
MAX_AHEAD = timedelta(days=60)
LIVE = (InterviewStatus.AWAITING_BOOKING, InterviewStatus.SCHEDULED)
CHANGEABLE = (*LIVE, InterviewStatus.NO_SHOW)  # a no-show can be given another time
RECOMMENDATIONS = {"hire": "Hire", "maybe": "Maybe", "no_hire": "No hire"}
INVITE_KEY = "interview_invitation"
SCHEDULED_KEY = "interview_scheduled"

DEFAULT_INVITE_SUBJECT = "Pick a time for your interview with BEING."
DEFAULT_INVITE_BODY = (
    "Hi {{candidate_name}},\n\n"
    "We'd love to talk to you about the {{role_title}} role. Please pick a time that works for you "
    "for {{interview_title}} ({{duration}} minutes):\n\n"
    "{{booking_link}}\n\n"
    "Team BEING."
)

DEFAULT_SCHEDULED_SUBJECT = "Your interview with BEING. on {{interview_time}}"
DEFAULT_SCHEDULED_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Your {{interview_title}} for the {{role_title}} role is on {{interview_time}} ({{duration}} minutes).\n\n"
    "Meeting link: {{meeting_link}}\n"
    "Details: {{booking_link}}\n\n"
    "Team BEING."
)


class InterviewError(ValueError):
    """Something about an interview that isn't allowed, with a message for the founder."""


class InterviewValidationError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("The interview has errors.")
        self.errors = errors


# ---------- Small helpers ----------

def rounds_for(hiring_round) -> int:
    """How many interview rounds this hiring round has (the role's default if left blank)."""
    return hiring_round.interview_rounds or hiring_round.job_role.default_interview_rounds or 1


def interviews_for(db: Session, application: Application) -> list[Interview]:
    return list(
        db.scalars(
            select(Interview)
            .where(Interview.application_id == application.id)
            .order_by(Interview.round_number, Interview.id)
        )
    )


def next_round_number(interviews: list[Interview], total: int) -> int | None:
    """The next round that can be set up, or None if one is in progress or all are done."""
    current = {
        i.round_number: i
        for i in interviews
        if i.status != InterviewStatus.CANCELLED
    }

    for number in range(1, total + 1):
        interview = current.get(number)
        if interview is None:
            return number
        if interview.status != InterviewStatus.COMPLETED:
            return None

    return None


def parse_ist(text: str) -> datetime:
    """A date-time box value like '2026-11-25T15:30', read as India time."""
    try:
        local = datetime.strptime(text.strip(), "%Y-%m-%dT%H:%M")
    except ValueError:
        raise InterviewError("Enter a date and a time.") from None

    return local.replace(tzinfo=IST).astimezone(timezone.utc)


def slot_times(interview: Interview) -> list[datetime]:
    return [
        datetime.fromisoformat(s)
        for s in (interview.offered_slots or [])
    ]


def booking_link(base_url: str, interview: Interview) -> str:
    return f"{base_url}/interview/{interview.booking_token}"


def ist_label(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%a, %d %b %Y, %I:%M %p") + " (India time)"


def _interview_stage(application: Application, number: int):
    """The nth interview-type stage of the round (or its last one)."""
    stages = [
        s
        for s in pipeline.ordered_stages(application.hiring_round)
        if s.stage_type == StageType.INTERVIEW
    ]
    return stages[min(number, len(stages)) - 1] if stages else None


# ---------- Reading the form ----------

@dataclass
class InterviewInput:
    round_number: int | None
    title: str | None = None
    mode: str = "slots"  # "slots" or "fixed"
    panel_ids: list[int] = field(default_factory=list)
    duration: int | None = 30
    slots: list[str] = field(default_factory=list)
    start: str = ""
    meeting_link: str | None = None
    instructions: str | None = None

    @classmethod
    def from_form(cls, form) -> "InterviewInput":
        def one(name):
            value = form.get(name)
            return value.strip() if isinstance(value, str) else ""

        def many(name):
            values = form.getlist(name) if hasattr(form, "getlist") else form.get(name, [])

            if isinstance(values, str):
                values = [values]

            return [
                v.strip()
                for v in values
                if isinstance(v, str) and v.strip()
            ]

        return cls(
            round_number=int(one("round_number")) if one("round_number").isdigit() else None,
            title=one("title") or None,
            mode="fixed" if one("mode") == "fixed" else "slots",
            panel_ids=[int(v) for v in many("panel") if v.isdigit()],
            duration=int(one("duration")) if one("duration").isdigit() else None,
            slots=many("slot"),
            start=one("start"),
            meeting_link=one("meeting_link") or None,
            instructions=one("instructions") or None,
        )


def _check_time(text: str, now: datetime) -> tuple[datetime | None, str | None]:
    try:
        moment = parse_ist(text)
    except InterviewError as exc:
        return None, str(exc)

    if moment < now + MIN_NOTICE:
        return None, "Each time must be at least an hour from now."

    if moment > now + MAX_AHEAD:
        return None, "Each time must be within the next 60 days."

    return moment, None


def check_link(link: str | None) -> str | None:
    if link and (not link.startswith("https://") or len(link) > 500):
        return "The meeting link must start with https:// (e.g. a Google Meet link)."

    return None


def validate_when(data: InterviewInput, now: datetime):
    """Checks just the time part: offered slots or one fixed time. Returns (errors, slots, start)."""
    errors: dict[str, str] = {}
    slots, start = [], None

    if data.mode == "slots":
        for text in data.slots:
            moment, problem = _check_time(text, now)

            if problem:
                errors["slots"] = problem
                break

            slots.append(moment)

        if "slots" not in errors:
            if len(set(slots)) != len(slots):
                errors["slots"] = "Two of the slots are the same time."
            elif not MIN_SLOTS <= len(slots) <= MAX_SLOTS:
                errors["slots"] = f"Offer between {MIN_SLOTS} and {MAX_SLOTS} time slots."

    else:
        if not data.start:
            errors["start"] = "Enter the interview time."
        else:
            start, problem = _check_time(data.start, now)

            if problem:
                errors["start"] = problem

    return errors, sorted(slots), start


def validate(db: Session, application: Application, data: InterviewInput, now: datetime):
    """Returns (errors, slot times, fixed start time)."""
    errors: dict[str, str] = {}

    if application.outcome != ApplicationOutcome.ACTIVE:
        errors["form"] = (
            f"{application.candidate.full_name} is not active, "
            "so an interview cannot be set up."
        )

    expected = next_round_number(
        interviews_for(db, application),
        rounds_for(application.hiring_round),
    )

    if expected is None or data.round_number != expected:
        errors["form"] = (
            "This interview round cannot be set up right now. "
            "Refresh the application page."
        )

    if not data.panel_ids:
        errors["panel"] = "Choose at least one founder for the panel."
    else:
        active = set(
            db.scalars(
                select(User.id).where(
                    User.id.in_(data.panel_ids),
                    User.is_active.is_(True),
                )
            )
        )

        if active != set(data.panel_ids):
            errors["panel"] = "Choose the panel from the list."

    if data.duration not in DURATIONS:
        errors["duration"] = "Choose how long the interview is."

    if data.title and len(data.title) > 150:
        errors["title"] = "Keep the title under 150 characters."

    if data.instructions and len(data.instructions) > 2000:
        errors["instructions"] = "Keep the notes under 2,000 characters."

    if problem := check_link(data.meeting_link):
        errors["meeting_link"] = problem

    when_errors, slots, start = validate_when(data, now)
    errors.update(when_errors)

    return errors, slots, start


# ---------- Emails and reminders ----------

def _queue(
    db: Session,
    application: Application,
    key: str,
    default_subject: str,
    default_body: str,
    values: dict,
    *,
    idempotency_key: str,
    actor: User | None,
) -> None:
    template = task_service._template(
        db,
        key,
        application.hiring_round.job_role_id,
    )

    try:
        subject = render(
            template.subject if template else default_subject,
            values,
        )
        body = render(
            template.body if template else default_body,
            values,
        )
    except TemplateError:
        template = None
        subject = render(default_subject, values)
        body = render(default_body, values)

    db.add(
        EmailMessage(
            application=application,
            template=template,
            template_key=key,
            to_email=application.candidate.email,
            subject=subject,
            body=body,
            status=EmailStatus.APPROVED,
            requires_approval=False,
            idempotency_key=idempotency_key,
            created_by_id=actor.id if actor else None,
        )
    )


def _values(interview: Interview, base_url: str) -> dict:
    application = interview.application

    return {
        "candidate_name": application.candidate.full_name.split()[0],
        "role_title": application.hiring_round.job_role.title,
        "interview_title": interview.title or f"Interview {interview.round_number}",
        "duration": interview.duration_minutes,
        "booking_link": booking_link(base_url, interview),
        "interview_time": (
            ist_label(interview.scheduled_start)
            if interview.scheduled_start
            else ""
        ),
        "meeting_link": interview.meeting_link or "we'll share it before the interview",
        "company_name": "BEING.",
    }


def queue_scheduled_email(
    db: Session,
    interview: Interview,
    base_url: str,
    actor: User | None,
    now: datetime | None = None,
) -> None:
    made = (now or now_utc()).strftime("%Y%m%d%H%M%S")
    stamp = interview.scheduled_start.strftime("%Y%m%d%H%M")

    _queue(
        db,
        interview.application,
        SCHEDULED_KEY,
        DEFAULT_SCHEDULED_SUBJECT,
        DEFAULT_SCHEDULED_BODY,
        _values(interview, base_url),
        idempotency_key=f"{SCHEDULED_KEY}:interview:{interview.id}:{stamp}:{made}",
        actor=actor,
    )


def schedule_reminders(db: Session, interview: Interview, now: datetime) -> None:
    """24-hour and 1-hour reminders. Phase 7's job runner sends them."""
    stamp = (
        f"{interview.scheduled_start:%Y%m%d%H%M}:"
        f"{now:%Y%m%d%H%M%S}"
    )

    for job_type, before in (
        (JobType.INTERVIEW_REMINDER_24H, timedelta(hours=24)),
        (JobType.INTERVIEW_REMINDER_1H, timedelta(hours=1)),
    ):
        run_at = interview.scheduled_start - before

        if run_at > now:
            db.add(
                ScheduledJob(
                    job_type=job_type,
                    run_at=run_at,
                    target_type="interview",
                    target_id=interview.id,
                    dedupe_key=f"{job_type.value}:interview:{interview.id}:{stamp}",
                )
            )


def cancel_pending_jobs(db: Session, interview: Interview) -> None:
    for job in db.scalars(
        select(ScheduledJob).where(
            ScheduledJob.target_type == "interview",
            ScheduledJob.target_id == interview.id,
            ScheduledJob.status == JobStatus.PENDING,
        )
    ):
        job.status = JobStatus.CANCELLED


# ---------- Google Calendar ----------

def _event_text(interview: Interview, base_url: str = "") -> tuple[str, str]:
    application = interview.application
    role = application.hiring_round.job_role.title

    summary = f"{interview.title} · {application.candidate.full_name} · {role}"

    panel = ", ".join(p.user.full_name for p in interview.participants if p.user)

    lines = [f"Interview with BEING. for the {role} role."]

    if panel:
        lines.append(f"Panel: {panel}")

    if interview.instructions:
        lines += ["", interview.instructions]

    if base_url:
        lines += ["", f"Interview page: {booking_link(base_url, interview)}"]

    return summary, "\n".join(lines)


def _calendar_failed(db: Session, interview: Interview, error: str) -> None:
    """Keep going without the calendar, and tell the Hiring Director to fix it by hand."""
    calendar_service.record_error(db, error)

    application = interview.application

    for director in db.scalars(
        select(User).where(
            User.is_hiring_director.is_(True),
            User.is_active.is_(True),
        )
    ):
        db.add(
            Notification(
                user_id=director.id,
                kind="calendar_failed",
                title=f"Calendar not updated: {application.candidate.full_name}",
                body=(
                    f"{interview.title}. Update the info@ calendar by hand. "
                    f"({error[:150]})"
                ),
                link=f"/applications/{application.id}#interviews",
            )
        )

    record(
        db,
        actor=None,
        action="interview.calendar_failed",
        entity_type="interview",
        entity_id=interview.id,
        note=error[:500],
    )


def sync_calendar(
    db: Session,
    interview: Interview,
    *,
    base_url: str = "",
) -> bool:
    """Make the info@ calendar match this interview. False if not connected or Google failed."""
    calendar = calendar_service.client_for(db)

    if calendar is None:
        return False

    try:
        if interview.status == InterviewStatus.SCHEDULED:
            if interview.calendar_event_id:
                calendar.update_time(
                    interview.calendar_event_id,
                    interview.scheduled_start,
                    interview.scheduled_end,
                )
            else:
                summary, description = _event_text(interview, base_url)

                event_id, meet = calendar.create_event(
                    summary=summary,
                    description=description,
                    start=interview.scheduled_start,
                    end=interview.scheduled_end,
                    attendee=interview.application.candidate.email,
                    meet=not interview.meeting_link,
                    location=interview.meeting_link,
                )

                interview.calendar_event_id = event_id

                if meet and not interview.meeting_link:
                    interview.meeting_link = meet

        elif interview.calendar_event_id:
            # Cancelled, or back to offering slots.
            calendar.delete_event(interview.calendar_event_id)
            interview.calendar_event_id = None

    except calendar_service.CalendarError as exc:
        _calendar_failed(db, interview, str(exc))
        return False

    db.flush()
    return True


def announce_time(
    db: Session,
    interview: Interview,
    *,
    base_url: str,
    actor: User | None,
    now: datetime,
) -> None:
    """A time is set: put it on the calendar (Google emails the candidate), or queue our own email."""
    if not sync_calendar(db, interview, base_url=base_url) or not interview.calendar_event_id:
        queue_scheduled_email(db, interview, base_url, actor, now)


# ---------- Actions ----------

def schedule(
    db: Session,
    application: Application,
    actor: User,
    data: InterviewInput,
    *,
    base_url: str,
    now: datetime | None = None,
) -> Interview:
    """Set up an interview. Everything is checked before anything changes. The caller commits."""
    now = now or now_utc()

    errors, slots, start = validate(db, application, data, now)

    if errors:
        raise InterviewValidationError(errors)

    number = data.round_number

    interview = Interview(
        application_id=application.id,
        round_number=number,
        title=data.title or f"Interview {number}",
        duration_minutes=data.duration,
        meeting_link=data.meeting_link,
        instructions=data.instructions,
        created_by_id=actor.id,
    )

    if data.mode == "slots":
        interview.status = InterviewStatus.AWAITING_BOOKING
        interview.offered_slots = [s.isoformat() for s in slots]
    else:
        interview.status = InterviewStatus.SCHEDULED
        interview.scheduled_start = start
        interview.scheduled_end = start + timedelta(minutes=data.duration)

    db.add(interview)
    db.flush()

    for user_id in data.panel_ids:
        db.add(
            InterviewParticipant(
                interview=interview,
                user_id=user_id,
            )
        )
    db.flush()  # save the panel now, so their names can go on the calendar event

    stage = _interview_stage(application, number)

    if stage is not None and (
        application.current_stage is None
        or application.current_stage.position < stage.position
    ):
        pipeline.move_to_stage(
            db,
            application,
            stage,
            actor,
            reason=f"{interview.title} set up",
            save_as_note=False,
        )

    if interview.status == InterviewStatus.SCHEDULED:
        announce_time(
            db,
            interview,
            base_url=base_url,
            actor=actor,
            now=now,
        )
        schedule_reminders(db, interview, now)
    else:
        _queue(
            db,
            application,
            INVITE_KEY,
            DEFAULT_INVITE_SUBJECT,
            DEFAULT_INVITE_BODY,
            _values(interview, base_url),
            idempotency_key=f"{INVITE_KEY}:interview:{interview.id}",
            actor=actor,
        )

    when = (
        ist_label(interview.scheduled_start)
        if interview.scheduled_start
        else "waiting for the candidate to pick a slot"
    )

    for user_id in data.panel_ids:
        if user_id != actor.id:
            db.add(
                Notification(
                    user_id=user_id,
                    kind="interview_panel",
                    title=f"You're on the panel: {application.candidate.full_name}",
                    body=f"{interview.title} · {when}",
                    link=f"/applications/{application.id}#interviews",
                )
            )

    record(
        db,
        actor=actor,
        action="interview.created",
        entity_type="interview",
        entity_id=interview.id,
        after={
            "application_id": application.id,
            "round": number,
            "mode": data.mode,
            "start": start.isoformat() if start else None,
            "slots": len(slots),
        },
    )

    db.flush()
    return interview


def _cancel_unsent_emails(db: Session, interview: Interview) -> None:
    for email in db.scalars(
        select(EmailMessage).where(
            or_(
                EmailMessage.idempotency_key.like(f"%:interview:{interview.id}"),
                EmailMessage.idempotency_key.like(f"%:interview:{interview.id}:%"),
            )
        )
    ):
        if email.status in (
            EmailStatus.DRAFT,
            EmailStatus.AWAITING_APPROVAL,
            EmailStatus.APPROVED,
        ):
            email.status = EmailStatus.CANCELLED  # never sent, so never will be


def cancel(
    db: Session,
    interview: Interview,
    actor: User,
    reason: str | None,
) -> None:
    if interview.status not in LIVE:
        raise InterviewError(
            "Only an interview that is waiting or scheduled can be cancelled."
        )

    reason = (reason or "").strip()[:1000]

    if not reason:
        raise InterviewError("Say why the interview is being cancelled.")

    interview.status = InterviewStatus.CANCELLED

    cancel_pending_jobs(db, interview)
    _cancel_unsent_emails(db, interview)

    sync_calendar(db, interview)  # removes the event, and Google tells the candidate

    record(
        db,
        actor=actor,
        action="interview.cancelled",
        entity_type="interview",
        entity_id=interview.id,
        note=reason,
    )

    db.flush()


def change_time(
    db: Session,
    interview: Interview,
    actor: User,
    data: InterviewInput,
    *,
    base_url: str,
    now: datetime | None = None,
) -> None:
    """Offer new slots or set a new time, e.g. after a reschedule request."""
    now = now or now_utc()

    if interview.status not in CHANGEABLE:
        raise InterviewError("Only a waiting, scheduled or no-show interview can be given a new time.")

    errors, slots, start = validate_when(data, now)

    if errors:
        raise InterviewValidationError(errors)

    cancel_pending_jobs(db, interview)
    _cancel_unsent_emails(db, interview)

    application = interview.application

    if data.mode == "slots":
        interview.status = InterviewStatus.AWAITING_BOOKING
        interview.offered_slots = [s.isoformat() for s in slots]
        interview.scheduled_start = None
        interview.scheduled_end = None

        sync_calendar(db, interview, base_url=base_url)  # removes the old event, if any

        _queue(
            db,
            application,
            INVITE_KEY,
            DEFAULT_INVITE_SUBJECT,
            DEFAULT_INVITE_BODY,
            _values(interview, base_url),
            idempotency_key=f"{INVITE_KEY}:interview:{interview.id}:{now:%Y%m%d%H%M%S}",
            actor=actor,
        )

        when = "new slots offered"

    else:
        interview.status = InterviewStatus.SCHEDULED
        interview.scheduled_start = start
        interview.scheduled_end = start + timedelta(
            minutes=interview.duration_minutes
        )

        announce_time(
            db,
            interview,
            base_url=base_url,
            actor=actor,
            now=now,
        )

        schedule_reminders(db, interview, now)
        when = ist_label(start)

    interview.reschedule_note = None  # the request has been dealt with

    for participant in interview.participants:
        if participant.user_id != actor.id:
            db.add(
                Notification(
                    user_id=participant.user_id,
                    kind="interview_changed",
                    title=f"Interview moved: {application.candidate.full_name}",
                    body=f"{interview.title} · {when}",
                    link=f"/applications/{application.id}#interviews",
                )
            )

    record(
        db,
        actor=actor,
        action="interview.time_changed",
        entity_type="interview",
        entity_id=interview.id,
        after={
            "mode": data.mode,
            "start": start.isoformat() if start else None,
            "slots": len(slots),
        },
    )

    db.flush()


def set_meeting_link(
    db: Session,
    interview: Interview,
    actor: User,
    link: str | None,
) -> None:
    if interview.status not in LIVE:
        raise InterviewError("This interview is no longer active.")

    link = (link or "").strip() or None

    if problem := check_link(link):
        raise InterviewError(problem)

    interview.meeting_link = link

    if interview.calendar_event_id and (
        calendar := calendar_service.client_for(db)
    ):
        _, description = _event_text(interview)

        try:
            calendar.update_details(
                interview.calendar_event_id,
                description=description,
                location=link,
            )
        except calendar_service.CalendarError as exc:
            _calendar_failed(db, interview, str(exc))

    record(
        db,
        actor=actor,
        action="interview.meeting_link_changed",
        entity_type="interview",
        entity_id=interview.id,
        after={"meeting_link": link},
    )

    db.flush()

# ---------- After the interview ----------

def mark_outcome(db: Session, interview: Interview, actor: User, outcome: str,
                 now: datetime | None = None) -> None:
    """Mark a scheduled interview as completed or a no-show, once its start time has passed."""
    now = now or now_utc()
    if outcome not in ("completed", "no_show"):
        raise InterviewError("Choose completed or no-show.")
    if interview.status != InterviewStatus.SCHEDULED:
        raise InterviewError("Only a scheduled interview can be marked.")
    if interview.scheduled_start > now:
        raise InterviewError("This interview has not started yet.")

    interview.status = InterviewStatus(outcome)
    cancel_pending_jobs(db, interview)
    application = interview.application
    if interview.status == InterviewStatus.COMPLETED:
        for participant in interview.participants:
            if participant.user_id != actor.id:
                db.add(Notification(user_id=participant.user_id, kind="feedback_needed",
                                    title=f"Add your feedback: {application.candidate.full_name}",
                                    body=f"{interview.title} · {application.hiring_round.job_role.title}",
                                    link=f"/applications/{application.id}#interviews"))
    record(db, actor=actor, action=f"interview.{outcome}", entity_type="interview", entity_id=interview.id)
    db.flush()


def save_feedback(db: Session, interview: Interview, actor: User, recommendation: str,
                  notes: str | None) -> InterviewFeedback:
    """Add or update one founder's feedback. Panel members and the Hiring Director only."""
    if interview.status != InterviewStatus.COMPLETED:
        raise InterviewError("Feedback can be added once the interview is marked completed.")
    panel = {p.user_id for p in interview.participants}
    if actor.id not in panel and not actor.is_hiring_director:
        raise InterviewError("Only the panel or the Hiring Director can add feedback.")
    try:
        choice = InterviewRecommendation(recommendation)
    except ValueError:
        raise InterviewError("Choose Hire, Maybe or No hire.") from None
    notes = (notes or "").strip() or None
    if notes and len(notes) > 3000:
        raise InterviewError("Keep the notes under 3,000 characters.")

    feedback = next((f for f in interview.feedback if f.interviewer_id == actor.id), None)
    if feedback is None:
        feedback = InterviewFeedback(interview=interview, interviewer_id=actor.id, recommendation=choice, notes=notes)
        db.add(feedback)
    else:
        feedback.recommendation = choice
        feedback.notes = notes
    db.flush()
    record(db, actor=actor, action="interview.feedback_saved", entity_type="interview", entity_id=interview.id,
           after={"recommendation": choice.value})

    given = {f.interviewer_id for f in interview.feedback}
    if panel and panel <= given:  # everyone on the panel has given feedback
        application = interview.application
        tally = Counter(RECOMMENDATIONS[f.recommendation.value] for f in interview.feedback)
        summary = " · ".join(f"{count} {label}" for label, count in tally.items())
        for director in db.scalars(select(User).where(User.is_hiring_director.is_(True), User.is_active.is_(True))):
            if director.id != actor.id:
                db.add(Notification(user_id=director.id, kind="feedback_complete",
                                    title=f"All feedback in: {application.candidate.full_name}",
                                    body=f"{interview.title} · {summary}",
                                    link=f"/applications/{application.id}#interviews"))
        db.flush()
    return feedback

# ---------- The card on the application page ----------

@dataclass
class FeedbackView:
    can_give: bool
    mine: InterviewFeedback | None
    visible: list[InterviewFeedback]
    hidden: int               # feedback this person can't see yet (they haven't given theirs)
    waiting_for: list[str]    # panel names still to give feedback
    counts: dict[str, int]    # {"hire": 2, "maybe": 1}


def feedback_view(interview: Interview, user: User) -> FeedbackView:
    panel = {p.user_id for p in interview.participants}
    given = {f.interviewer_id: f for f in interview.feedback}
    mine = given.get(user.id)
    on_panel = user.id in panel
    show_all = mine is not None or not on_panel  # panel members see others only after giving theirs
    ordered = sorted(interview.feedback, key=lambda f: f.id or 0)
    return FeedbackView(
        can_give=on_panel or user.is_hiring_director, mine=mine,
        visible=ordered if show_all else [], hidden=0 if show_all else len(ordered),
        waiting_for=[p.user.full_name for p in interview.participants if p.user_id not in given],
        counts=dict(Counter(f.recommendation.value for f in ordered)),
    )


@dataclass
class InterviewCard:
    interviews: list[Interview]
    total_rounds: int
    next_round: int | None
    can_schedule: bool
    blocked_reason: str | None = None
    slots: dict[int, list[datetime]] = field(default_factory=dict)
    links: dict[int, str] = field(default_factory=dict)
    whatsapp: dict[int, str] = field(default_factory=dict)
    can_mark: dict[int, bool] = field(default_factory=dict)
    feedback: dict[int, FeedbackView] = field(default_factory=dict)


def card(db: Session, application: Application, user: User, *, base_url: str,
         now: datetime | None = None) -> InterviewCard:
    now = now or now_utc()
    interviews = interviews_for(db, application)
    total = rounds_for(application.hiring_round)
    number = next_round_number(interviews, total)
    active = application.outcome == ApplicationOutcome.ACTIVE
    result = InterviewCard(interviews=interviews, total_rounds=total, next_round=number,
                           can_schedule=active and number is not None)
    if not active:
        result.blocked_reason = "Interviews can only be set up for active applicants."
    elif number is None:
        if any(i.status == InterviewStatus.NO_SHOW for i in interviews):
            result.blocked_reason = "The last interview was a no-show. Give them another time, or make a decision."
        elif sum(1 for i in interviews if i.status == InterviewStatus.COMPLETED) >= total:
            result.blocked_reason = f"All {total} interview round{'s' if total != 1 else ''} done. Next: the decision."
        else:
            result.blocked_reason = "Finish the current interview before setting up the next one."

    wa = candidate_service.whatsapp_link(application.candidate.phone)
    first = application.candidate.full_name.split()[0]
    for interview in interviews:
        result.slots[interview.id] = slot_times(interview)
        result.can_mark[interview.id] = (interview.status == InterviewStatus.SCHEDULED
                                         and interview.scheduled_start <= now)
        if interview.status == InterviewStatus.COMPLETED:
            result.feedback[interview.id] = feedback_view(interview, user)
        if interview.status in LIVE:
            link = booking_link(base_url, interview)
            result.links[interview.id] = link
            if wa:
                if interview.status == InterviewStatus.SCHEDULED:
                    message = (f"Hi {first}, your BEING. interview is on {ist_label(interview.scheduled_start)}. "
                               f"Details: {link}")
                else:
                    message = f"Hi {first}, please pick a time for your BEING. interview here: {link}"
                result.whatsapp[interview.id] = f"{wa}{'&' if '?' in wa else '?'}text={quote(message)}"
    return result