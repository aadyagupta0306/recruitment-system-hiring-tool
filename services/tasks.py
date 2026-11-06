"""Sending trial tasks to applicants: the brief copy, deadline, stage move, email and reminders."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Application, EmailMessage, EmailTemplate, ScheduledJob, TaskAssignment, TaskBrief, User, StoredFile, TaskSubmission
from models.enums import (ApplicationOutcome, EmailStatus, JobStatus, JobType, StageType,
                          TaskBriefStatus, TaskPolicy, TaskStatus, ExtensionStatus)
from services import briefs as brief_service
from services import candidates as candidate_service
from services import pipeline
from services.audit import record
from services.clock import IST, now_utc
from services.email_templates import TemplateError, render

INVITE_KEY = "task_invitation"
DEFAULT_INVITE_SUBJECT = "Your trial task for {{role_title}} at BEING."
DEFAULT_INVITE_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Thanks for applying for the {{role_title}} role. We'd like you to try a short trial task: {{task_title}}.\n\n"
    "Open your task here: {{task_link}}\n"
    "Deadline: {{deadline}}\n\n"
    "The brief, any reference files and the place to submit your work are all on that page. "
    "If you need more time, you can ask for one extension from the same page.\n\n"
    "Team BEING."
)

OPEN_STATUSES = (TaskStatus.SENT, TaskStatus.SUBMITTED)                           # blocks sending another
LIVE_STATUSES = (TaskStatus.SENT, TaskStatus.SUBMITTED, TaskStatus.NOT_SUBMITTED)  # shown with its link
REMINDER_BEFORE = timedelta(hours=6)
MIN_NOTICE = timedelta(hours=1)
MAX_AHEAD = timedelta(days=30)


class TaskError(ValueError):
    """Something about a task that isn't allowed, with a message for the founder."""


# ---------- Small helpers ----------

def policy_for(hiring_round) -> TaskPolicy:
    """The round's own task policy, or the job role's default if the round leaves it blank."""
    return hiring_round.task_policy or hiring_round.job_role.default_task_policy


def task_stage(application: Application):
    """The round's first 'task' type stage, if it has one."""
    return next((s for s in pipeline.ordered_stages(application.hiring_round)
                 if s.stage_type == StageType.TASK), None)


def latest_assignment(db: Session, application: Application) -> TaskAssignment | None:
    return db.scalar(select(TaskAssignment).where(TaskAssignment.application_id == application.id)
                     .order_by(TaskAssignment.id.desc()).limit(1))


def approved_briefs(db: Session, job_role_id: int) -> list[TaskBrief]:
    return list(db.scalars(select(TaskBrief).where(TaskBrief.job_role_id == job_role_id,
                                                   TaskBrief.status == TaskBriefStatus.APPROVED)
                           .order_by(TaskBrief.title)))


def task_link(base_url: str, assignment: TaskAssignment) -> str:
    return f"{base_url}/task/{assignment.submission_token}"


def ist_label(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%d %b %Y, %I:%M %p") + " (India time)"


def parse_deadline(text: str) -> datetime:
    """A date-time box value like '2026-11-02T18:00', read as India time."""
    try:
        local = datetime.strptime(text.strip(), "%Y-%m-%dT%H:%M")
    except ValueError:
        raise TaskError("Enter the deadline as a date and a time.") from None
    return local.replace(tzinfo=IST).astimezone(timezone.utc)


def time_left(deadline: datetime, now: datetime) -> tuple[str, bool]:
    """('1d 4h left', False) or ('Overdue by 3h 10m', True)."""
    seconds = (deadline - now).total_seconds()
    overdue = seconds < 0
    days, rest = divmod(int(abs(seconds)), 86400)
    hours, minutes = rest // 3600, (rest % 3600) // 60
    text = f"{days}d {hours}h" if days else f"{hours}h {minutes}m" if hours else f"{minutes}m"
    return (f"Overdue by {text}" if overdue else f"{text} left"), overdue


def payment_terms(brief: TaskBrief) -> str | None:
    if not brief.is_paid:
        return None
    terms = f"₹{brief.payment_amount:,}" if brief.payment_amount else "Paid"
    return f"{terms} · {brief.payment_note}"[:200] if brief.payment_note else terms


def snapshot(brief: TaskBrief) -> dict:
    """An exact copy of the brief as the candidate receives it."""
    return {
        "brief_id": brief.id,
        "title": brief.title,
        "deliverables": brief.deliverables,
        "context": brief.context,
        "format_specs": brief.format_specs,
        "evaluation_criteria": brief.evaluation_criteria,
        "submission_instructions": brief.submission_instructions,
        "time_allowed_hours": brief.default_deadline_hours,
        "is_paid": brief.is_paid,
        "payment_amount": brief.payment_amount,
        "payment_note": brief.payment_note,
        "involves_client_work": brief.involves_client_work,
        "reference_links": list(brief.reference_links or []),
        "instructions_file_id": brief.instructions_file_id,
        "instructions_filename": brief.instructions_file.original_filename if brief.instructions_file else None,
        "contact_name": brief.contact_user.full_name if brief.contact_user else None,
        "approved_at": brief.approved_at.isoformat() if brief.approved_at else None,
    }


def _check_can_give_task(db: Session, application: Application) -> None:
    name = application.candidate.full_name
    if application.outcome != ApplicationOutcome.ACTIVE:
        raise TaskError(f"{name} is not active, so a task cannot be given. Reactivate them first.")
    if policy_for(application.hiring_round) == TaskPolicy.NOT_APPLICABLE:
        raise TaskError("This round has no trial task.")
    current = latest_assignment(db, application)
    if current and current.status in OPEN_STATUSES:
        raise TaskError(f"{name} already has an open task. Cancel it first to send a different one.")


# ---------- Email and reminders ----------

def _template(db: Session, key: str, role_id: int):
    """The role's own template if it has one, otherwise the default (both edited in Phase 7)."""
    active = EmailTemplate.is_active.is_(True)
    return (db.scalar(select(EmailTemplate).where(EmailTemplate.key == key, EmailTemplate.job_role_id == role_id, active))
            or db.scalar(select(EmailTemplate).where(EmailTemplate.key == key, EmailTemplate.job_role_id.is_(None), active)))


def _queue_invitation(db: Session, application: Application, assignment: TaskAssignment,
                      actor: User, base_url: str) -> EmailMessage:
    candidate, role = application.candidate, application.hiring_round.job_role
    values = {
        "candidate_name": candidate.full_name.split()[0],
        "role_title": role.title,
        "task_title": assignment.brief_snapshot["title"],
        "task_link": task_link(base_url, assignment),
        "deadline": ist_label(assignment.current_deadline),
        "company_name": "BEING.",
    }
    template = _template(db, INVITE_KEY, role.id)
    try:
        subject = render(template.subject if template else DEFAULT_INVITE_SUBJECT, values)
        body = render(template.body if template else DEFAULT_INVITE_BODY, values)
    except TemplateError:  # a custom template used a placeholder we don't have here
        template = None
        subject, body = render(DEFAULT_INVITE_SUBJECT, values), render(DEFAULT_INVITE_BODY, values)

    email = EmailMessage(
        application=application, template=template, template_key=INVITE_KEY,
        to_email=candidate.email, subject=subject, body=body,
        status=EmailStatus.APPROVED, requires_approval=False,  # the brief itself was already approved
        idempotency_key=f"{INVITE_KEY}:assignment:{assignment.id}", created_by_id=actor.id,
    )
    db.add(email)
    return email


def schedule_deadline_jobs(db: Session, assignment: TaskAssignment, now: datetime) -> None:
    """The 6-hours-before reminder and the deadline-passed check. Phase 7 runs them."""
    deadline = assignment.current_deadline
    stamp = deadline.strftime("%Y%m%d%H%M")  # a new deadline (after an extension) gets new jobs
    jobs = [(JobType.TASK_DEADLINE_PASSED, deadline)]
    if deadline - REMINDER_BEFORE > now:
        jobs.append((JobType.TASK_DEADLINE_REMINDER, deadline - REMINDER_BEFORE))
    for job_type, run_at in jobs:
        db.add(ScheduledJob(job_type=job_type, run_at=run_at, target_type="task_assignment",
                            target_id=assignment.id,
                            dedupe_key=f"{job_type.value}:assignment:{assignment.id}:{stamp}"))


def cancel_pending_jobs(db: Session, assignment: TaskAssignment) -> None:
    for job in db.scalars(select(ScheduledJob).where(ScheduledJob.target_type == "task_assignment",
                                                     ScheduledJob.target_id == assignment.id,
                                                     ScheduledJob.status == JobStatus.PENDING)):
        job.status = JobStatus.CANCELLED


# ---------- Actions ----------

def send_task(db: Session, application: Application, brief: TaskBrief, actor: User, *,
              base_url: str, deadline: datetime | None = None, now: datetime | None = None) -> TaskAssignment:
    """Send an approved brief. Everything is checked before anything changes. The caller commits."""
    now = now or now_utc()
    _check_can_give_task(db, application)
    if brief.status != TaskBriefStatus.APPROVED:
        raise TaskError("Only an approved brief can be sent.")
    if brief.job_role_id != application.hiring_round.job_role_id:
        raise TaskError("That brief is for a different job role.")
    deadline = deadline or now + timedelta(hours=brief.default_deadline_hours)
    if deadline < now + MIN_NOTICE:
        raise TaskError("The deadline must be at least an hour from now.")
    if deadline > now + MAX_AHEAD:
        raise TaskError("The deadline can be at most 30 days away.")

    assignment = TaskAssignment(
        application_id=application.id, brief_id=brief.id, status=TaskStatus.SENT,
        brief_snapshot=snapshot(brief), is_paid=brief.is_paid, payment_terms=payment_terms(brief),
        sent_at=now, original_deadline=deadline, current_deadline=deadline, assigned_by_id=actor.id,
    )
    db.add(assignment)
    db.flush()  # gives it an id and its private submission token

    stage = task_stage(application)
    if stage is not None and application.current_stage_id != stage.id:
        pipeline.move_to_stage(db, application, stage, actor, reason=f"Trial task sent: {brief.title}",
                               save_as_note=False)

    _queue_invitation(db, application, assignment, actor, base_url)
    schedule_deadline_jobs(db, assignment, now)
    record(db, actor=actor, action="task.sent", entity_type="task_assignment", entity_id=assignment.id,
           after={"application_id": application.id, "brief_id": brief.id, "deadline": deadline.isoformat()})
    db.flush()
    return assignment


def skip_task(db: Session, application: Application, actor: User, reason: str | None) -> TaskAssignment:
    _check_can_give_task(db, application)
    reason = (reason or "").strip()[:1000]
    if not reason:
        raise TaskError("Say why the task is being skipped.")
    if policy_for(application.hiring_round) == TaskPolicy.REQUIRED and not actor.is_hiring_director:
        raise TaskError("This round requires a task. Only the Hiring Director can skip it.")
    assignment = TaskAssignment(application_id=application.id, status=TaskStatus.SKIPPED,
                                skip_reason=reason, assigned_by_id=actor.id)
    db.add(assignment)
    db.flush()
    record(db, actor=actor, action="task.skipped", entity_type="task_assignment", entity_id=assignment.id,
           note=reason)
    return assignment


def cancel_task(db: Session, assignment: TaskAssignment, actor: User, reason: str | None) -> None:
    if assignment.status not in (TaskStatus.SENT, TaskStatus.NOT_SUBMITTED):
        raise TaskError("Only a task that is still waiting for work can be cancelled.")
    reason = (reason or "").strip()[:1000]
    if not reason:
        raise TaskError("Say why the task is being cancelled.")
    assignment.status = TaskStatus.CANCELLED
    cancel_pending_jobs(db, assignment)
    for email in db.scalars(select(EmailMessage).where(
            EmailMessage.idempotency_key == f"{INVITE_KEY}:assignment:{assignment.id}")):
        if email.status in (EmailStatus.DRAFT, EmailStatus.AWAITING_APPROVAL, EmailStatus.APPROVED):
            email.status = EmailStatus.CANCELLED  # never sent, so never will be
    record(db, actor=actor, action="task.cancelled", entity_type="task_assignment", entity_id=assignment.id,
           note=reason)
    db.flush()


# ---------- The card on the application page ----------

@dataclass
class TaskPanel:
    policy: TaskPolicy
    assignment: TaskAssignment | None
    can_send: bool
    can_skip: bool
    briefs: list[tuple[TaskBrief, str]] = field(default_factory=list)  # (brief, "2 days")
    link: str | None = None
    whatsapp: str | None = None
    time_left: str | None = None
    overdue: bool = False
    submission: TaskSubmission | None = None
    files: list[StoredFile] = field(default_factory=list)


def panel(db: Session, application: Application, user: User, *, base_url: str,
          now: datetime | None = None) -> TaskPanel:
    now = now or now_utc()
    policy = policy_for(application.hiring_round)
    assignment = latest_assignment(db, application)
    can_send = (application.outcome == ApplicationOutcome.ACTIVE and policy != TaskPolicy.NOT_APPLICABLE
                and not (assignment and assignment.status in OPEN_STATUSES))
    result = TaskPanel(policy=policy, assignment=assignment, can_send=can_send,
                       can_skip=can_send and (policy == TaskPolicy.OPTIONAL or user.is_hiring_director))
    if can_send:
        result.briefs = [(b, brief_service.time_label(b.default_deadline_hours))
                         for b in approved_briefs(db, application.hiring_round.job_role_id)]

    if assignment and assignment.status in LIVE_STATUSES:
        result.link = task_link(base_url, assignment)
        if assignment.status == TaskStatus.SENT:
            result.time_left, result.overdue = time_left(assignment.current_deadline, now)
        wa = candidate_service.whatsapp_link(application.candidate.phone)
        if wa:
            message = (f"Hi {application.candidate.full_name.split()[0]}, here is your BEING. trial task for "
                       f"{application.hiring_round.job_role.title}: {result.link}\n"
                       f"Deadline: {ist_label(assignment.current_deadline)}")
            result.whatsapp = f"{wa}{'&' if '?' in wa else '?'}text={quote(message)}"
        if assignment and assignment.submissions:
            result.submission = assignment.submissions[-1]
            result.files = list(db.scalars(select(StoredFile)
                                       .where(StoredFile.task_submission_id == result.submission.id)
                                       .order_by(StoredFile.id)))
    return result

# ---------- Extension decisions (Hiring Director only) ----------

EXT_APPROVED_KEY = "task_extension_approved"
EXT_DECLINED_KEY = "task_extension_declined"
DEFAULT_EXT_APPROVED_SUBJECT = "Your extension is approved"
DEFAULT_EXT_APPROVED_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Good news: your extension for the {{task_title}} task has been approved. "
    "Your new deadline is {{deadline}}.\n\n"
    "Your task page: {{task_link}}\n\n"
    "Team BEING."
)
DEFAULT_EXT_DECLINED_SUBJECT = "About your extension request"
DEFAULT_EXT_DECLINED_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Thanks for letting us know. We're not able to extend the deadline for the {{task_title}} task "
    "this time, so it stays {{deadline}}.\n\n"
    "Your task page: {{task_link}}\n\n"
    "Team BEING."
)


def _queue_update(db: Session, assignment: TaskAssignment, key: str, default_subject: str,
                  default_body: str, *, base_url: str, actor: User) -> None:
    application = assignment.application
    candidate, role = application.candidate, application.hiring_round.job_role
    values = {
        "candidate_name": candidate.full_name.split()[0], "role_title": role.title,
        "task_title": (assignment.brief_snapshot or {}).get("title", "trial task"),
        "task_link": task_link(base_url, assignment), "deadline": ist_label(assignment.current_deadline),
        "company_name": "BEING.",
    }
    template = _template(db, key, role.id)
    try:
        subject = render(template.subject if template else default_subject, values)
        body = render(template.body if template else default_body, values)
    except TemplateError:
        template = None
        subject, body = render(default_subject, values), render(default_body, values)
    db.add(EmailMessage(application=application, template=template, template_key=key,
                        to_email=candidate.email, subject=subject, body=body,
                        status=EmailStatus.APPROVED, requires_approval=False,
                        idempotency_key=f"{key}:assignment:{assignment.id}", created_by_id=actor.id))


def _waiting_extension(assignment: TaskAssignment, actor: User):
    if not actor.is_hiring_director:
        raise TaskError("Only the Hiring Director can decide on extensions.")
    extension = assignment.extension
    if extension is None or extension.status != ExtensionStatus.REQUESTED:
        raise TaskError("There is no extension request waiting for a decision.")
    if assignment.status not in (TaskStatus.SENT, TaskStatus.NOT_SUBMITTED):
        raise TaskError("This task is no longer waiting for work.")
    return extension


def approve_extension(db: Session, assignment: TaskAssignment, actor: User, *, base_url: str,
                      now: datetime | None = None) -> None:
    now = now or now_utc()
    extension = _waiting_extension(assignment, actor)
    if extension.requested_deadline <= now:
        raise TaskError("The requested deadline has already passed. Decline it, or cancel and resend the task.")

    extension.status = ExtensionStatus.APPROVED
    extension.decided_by_id = actor.id
    extension.decided_at = now
    assignment.current_deadline = extension.requested_deadline
    assignment.status = TaskStatus.SENT  # re-opens the page if the old deadline had already passed
    cancel_pending_jobs(db, assignment)
    schedule_deadline_jobs(db, assignment, now)
    _queue_update(db, assignment, EXT_APPROVED_KEY, DEFAULT_EXT_APPROVED_SUBJECT, DEFAULT_EXT_APPROVED_BODY,
                  base_url=base_url, actor=actor)
    record(db, actor=actor, action="task.extension_approved", entity_type="task_assignment",
           entity_id=assignment.id, after={"deadline": assignment.current_deadline.isoformat()})
    db.flush()


def decline_extension(db: Session, assignment: TaskAssignment, actor: User, *, base_url: str,
                      now: datetime | None = None) -> None:
    now = now or now_utc()
    extension = _waiting_extension(assignment, actor)
    extension.status = ExtensionStatus.DECLINED
    extension.decided_by_id = actor.id
    extension.decided_at = now
    _queue_update(db, assignment, EXT_DECLINED_KEY, DEFAULT_EXT_DECLINED_SUBJECT, DEFAULT_EXT_DECLINED_BODY,
                  base_url=base_url, actor=actor)
    record(db, actor=actor, action="task.extension_declined", entity_type="task_assignment",
           entity_id=assignment.id)
    db.flush()