"""The job runner: scheduled reminders, missed deadlines, the daily summary, and sending queued email.

On the live server it runs every minute in the background (RUN_JOBS=true). Locally, use the
"Run all jobs now" button on the Emails page.
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

import config
from models import EmailMessage, Interview, Notification, ScheduledJob, TaskAssignment
from models.enums import (EmailStatus, InterviewStatus, JobStatus, JobType, StageType, TaskStatus)
from services import app_settings, dashboard, interview_board, mailer, task_board
from services import interviews as interview_service
from services import task_portal
from services import tasks as task_service
from services.clock import IST, now_utc
from services.email_templates import TemplateError, render
from services.pipeline import ON_BOARD

logger = logging.getLogger("being.jobs")

MAX_ATTEMPTS = 3
RETRY_AFTER = timedelta(minutes=5)
LOCK_KEY = 726347  # any fixed number; only one runner can hold it at a time
RUNNER_KEY = "job_runner"
SUMMARY_KEY = "daily_summary_last"
SUMMARY_HOUR = 9  # India time

TASK_REMINDER_SUBJECT = "Reminder: your BEING. trial task is due soon"
TASK_REMINDER_BODY = (
    "Hi {{candidate_name}},\n\n"
    "A quick reminder that your trial task for the {{role_title}} role, {{task_title}}, is due on {{task_deadline}}.\n\n"
    "Submit it here: {{task_link}}\n\n"
    "Team BEING."
)
INTERVIEW_REMINDER_SUBJECT = "Reminder: your interview with BEING. on {{interview_time}}"
INTERVIEW_REMINDER_BODY = (
    "Hi {{candidate_name}},\n\n"
    "A reminder that your interview for the {{role_title}} role is on {{interview_time}}.\n\n"
    "Meeting link: {{meeting_link}}\n"
    "Details: {{booking_link}}\n\n"
    "See you then!\n"
    "Team BEING."
)


# ---------- Queuing an email (once) ----------

def _queue(db: Session, application, key: str, subject: str, body: str, values: dict, idempotency_key: str) -> bool:
    """Queue an automatic email unless one with this key already exists. Returns True if queued."""
    if db.scalar(select(EmailMessage.id).where(EmailMessage.idempotency_key == idempotency_key)) is not None:
        return False
    template = task_service._template(db, key, application.hiring_round.job_role_id)
    try:
        subject_text = render(template.subject if template else subject, values)
        body_text = render(template.body if template else body, values)
    except TemplateError:
        template = None
        subject_text, body_text = render(subject, values), render(body, values)
    db.add(EmailMessage(application=application, template=template, template_key=key,
                        to_email=application.candidate.email, subject=subject_text, body=body_text,
                        status=EmailStatus.APPROVED, requires_approval=False, idempotency_key=idempotency_key))
    return True


# ---------- One handler per job type ----------

def _task_reminder(db: Session, job: ScheduledJob, now: datetime) -> None:
    assignment = db.get(TaskAssignment, job.target_id)
    if assignment is None or assignment.status != TaskStatus.SENT or assignment.current_deadline <= now:
        return  # submitted, cancelled or already past: nothing to remind
    application = assignment.application
    _queue(db, application, "task_reminder", TASK_REMINDER_SUBJECT, TASK_REMINDER_BODY, {
        "candidate_name": application.candidate.full_name.split()[0],
        "role_title": application.hiring_round.job_role.title,
        "task_title": (assignment.brief_snapshot or {}).get("title", "trial task"),
        "task_deadline": task_service.ist_label(assignment.current_deadline),
        "task_link": task_service.task_link(config.PUBLIC_BASE_URL, assignment),
        "company_name": "BEING.",
    }, idempotency_key=f"task_reminder:assignment:{assignment.id}:{assignment.current_deadline:%Y%m%d%H%M}")


def _task_deadline_passed(db: Session, job: ScheduledJob, now: datetime) -> None:
    task_board.mark_missed(db, now)  # marks every overdue task, and notifies once each


def _task_review_overdue(db: Session, job: ScheduledJob, now: datetime) -> None:
    assignment = db.get(TaskAssignment, job.target_id)
    if assignment is None or assignment.status != TaskStatus.SUBMITTED:
        return
    application = assignment.application
    stage = application.current_stage
    if application.outcome not in ON_BOARD or stage is None or stage.stage_type != StageType.TASK:
        return  # they've already been moved on, so it was reviewed
    for person in task_portal._people_to_tell(db, assignment):
        db.add(Notification(user_id=person.id, kind="task_review_overdue",
                            title=f"Task waiting 48h for review: {application.candidate.full_name}",
                            body=(assignment.brief_snapshot or {}).get("title", "Trial task"),
                            link=f"/applications/{application.id}#trial-task"))


def _interview_reminder(which: str):
    def handler(db: Session, job: ScheduledJob, now: datetime) -> None:
        interview = db.get(Interview, job.target_id)
        if interview is None or interview.status != InterviewStatus.SCHEDULED or interview.scheduled_start <= now:
            return
        application = interview.application
        _queue(db, application, "interview_reminder", INTERVIEW_REMINDER_SUBJECT, INTERVIEW_REMINDER_BODY, {
            "candidate_name": application.candidate.full_name.split()[0],
            "role_title": application.hiring_round.job_role.title,
            "interview_time": interview_service.ist_label(interview.scheduled_start),
            "meeting_link": interview.meeting_link or "we'll share it before the interview",
            "booking_link": interview_service.booking_link(config.PUBLIC_BASE_URL, interview),
            "company_name": "BEING.",
        }, idempotency_key=f"interview_reminder_{which}:interview:{interview.id}:{interview.scheduled_start:%Y%m%d%H%M}")
        if which == "1h":
            for participant in interview.participants:
                db.add(Notification(user_id=participant.user_id, kind="interview_soon",
                                    title=f"Interview in 1 hour: {application.candidate.full_name}",
                                    body=f"{interview.title} · {interview.meeting_link or 'no meeting link yet'}",
                                    link=f"/applications/{application.id}#interviews"))
    return handler


def _nothing(db: Session, job: ScheduledJob, now: datetime) -> None:
    """Job types handled elsewhere (form auto-close happens when the link is opened)."""


HANDLERS = {
    JobType.TASK_DEADLINE_REMINDER: _task_reminder,
    JobType.TASK_DEADLINE_PASSED: _task_deadline_passed,
    JobType.TASK_REVIEW_OVERDUE: _task_review_overdue,
    JobType.INTERVIEW_REMINDER_24H: _interview_reminder("24h"),
    JobType.INTERVIEW_REMINDER_1H: _interview_reminder("1h"),
    JobType.FORM_AUTO_CLOSE: _nothing,
    JobType.HIRING_SUMMARY: _nothing,
}


# ---------- The daily summary ----------

def maybe_daily_summary(db: Session, now: datetime) -> bool:
    """Queue the 9 AM summary email to info@, once a day. Returns True if queued now."""
    local = now.astimezone(IST)
    today = local.date().isoformat()
    key = f"daily_summary:{today}"
    if local.hour < SUMMARY_HOUR or app_settings.get(db, SUMMARY_KEY) == today:
        return False
    if db.scalar(select(EmailMessage.id).where(EmailMessage.idempotency_key == key)) is not None:
        app_settings.put(db, SUMMARY_KEY, today)
        return False

    d = dashboard.build(db, now)
    today_rows = [r for r in interview_board.upcoming(db, None, now) if r.late]  # "late" = today on that list
    lines = [
        f"Good morning! Here's where hiring stands on {local:%A, %d %B}.",
        "",
        f"New applications (last 7 days): {d.new_this_week}",
        f"Waiting for a first review: {d.awaiting_review}" + (f" ({d.overdue} past the reply promise)" if d.overdue else ""),
        f"Task submissions to review: {d.tasks_to_review}",
        f"Extension requests waiting: {d.extension_requests}",
        f"Interviews this week: {d.interviews_this_week}",
        f"Offers awaiting approval: {d.offers_waiting}",
        f"Contracts to finish: {d.contracts_to_finish}",
        f"Emails that failed: {mailer.counts(db)['failed']}",
        "",
        "Interviews today:",
    ]
    lines += [f"- {r.label.replace('Today · ', '')} · {r.application.candidate.full_name} · "
              f"{r.application.hiring_round.job_role.title}" for r in today_rows] or ["- None"]
    lines += ["", f"Open the RMS: {config.PUBLIC_BASE_URL}/", "", "Team BEING. RMS"]
    db.add(EmailMessage(application=None, template_key="daily_summary", to_email=mailer._from_address(db),
                        subject=f"BEING. hiring summary · {local:%a %d %b}", body="\n".join(lines),
                        status=EmailStatus.APPROVED, requires_approval=False, idempotency_key=key))
    app_settings.put(db, SUMMARY_KEY, today)
    return True


# ---------- One run ----------

@dataclass
class RunResult:
    jobs_done: int = 0
    jobs_failed: int = 0
    missed_marked: int = 0
    summary_queued: bool = False
    emails_sent: int = 0
    emails_note: str | None = None


def run_once(db: Session, now: datetime | None = None) -> RunResult:
    """Do everything that's due. Saves after each piece, so one failure never undoes the rest."""
    now = now or now_utc()
    result = RunResult()

    due = list(db.scalars(select(ScheduledJob)
                          .where(ScheduledJob.status == JobStatus.PENDING, ScheduledJob.run_at <= now)
                          .order_by(ScheduledJob.run_at).limit(500).with_for_update(skip_locked=True)))
    for job in due:
        handler = HANDLERS.get(job.job_type, _nothing)
        try:
            with db.begin_nested():  # a failing handler's changes are undone, the job is kept
                handler(db, job, now)
            job.status = JobStatus.DONE
            job.completed_at = now
            job.last_error = None
            result.jobs_done += 1
        except Exception as exc:  # noqa: BLE001 (any error in one job must not stop the others)
            logger.exception("Job %s failed", job.id)
            job.attempts += 1
            job.last_error = str(exc)[:1000]
            if job.attempts >= MAX_ATTEMPTS:
                job.status = JobStatus.FAILED
            else:
                job.run_at = now + RETRY_AFTER
            result.jobs_failed += 1
        db.commit()

    result.missed_marked = task_board.mark_missed(db, now)
    result.summary_queued = maybe_daily_summary(db, now)
    db.commit()

    sending = mailer.send_due(db, now=now)
    result.emails_sent, result.emails_note = sending.sent, sending.stopped

    app_settings.put(db, RUNNER_KEY, {"last_run": now.isoformat(), "jobs": result.jobs_done,
                                      "failed": result.jobs_failed, "sent": result.emails_sent})
    db.commit()
    return result


# ---------- Running in the background (live server only) ----------

def run_with_lock() -> RunResult | None:
    """One run, but only if no other runner is busy. Returns None if another one holds the lock."""
    from database.connection import SessionLocal, engine

    with engine.connect() as conn:
        if not conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}).scalar():
            return None
        try:
            with SessionLocal() as db:
                return run_once(db)
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
            conn.commit()


async def run_forever(interval_seconds: int = 60) -> None:
    logger.info("Job runner started")
    while True:
        try:
            await asyncio.to_thread(run_with_lock)
        except Exception:  # noqa: BLE001 (keep the runner alive whatever happens)
            logger.exception("Job runner run failed")
        await asyncio.sleep(interval_seconds)