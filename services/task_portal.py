"""The candidate's side of a trial task: the private page and handing in work."""
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import (EmailMessage, Notification, ScheduledJob, StoredFile, TaskAssignment, TaskExtension,
                    TaskSubmission, User)
from models.enums import EmailStatus, JobType, TaskStatus
from services import storage
from services import tasks as task_service
from services.audit import record
from services.clock import now_utc
from services.email_templates import TemplateError, render
from services.pipeline import ON_BOARD

ALLOWED_EXTENSIONS = ("pdf", "jpg", "jpeg", "png", "doc", "docx")
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 5
MAX_LINKS = 10
GRACE = timedelta(minutes=15)          # uploads finishing just after the deadline still count (marked late)
REVIEW_WITHIN = timedelta(hours=48)    # SOP: submissions should be reviewed within 48 hours

RECEIVED_KEY = "task_received"
DEFAULT_RECEIVED_SUBJECT = "We've received your trial task"
DEFAULT_RECEIVED_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Thanks for submitting your trial task for the {{role_title}} role. "
    "We've received it and will review it soon.\n\n"
    "Team BEING."
)

OPEN, SUBMITTED, CLOSED, INACTIVE = "open", "submitted", "closed", "inactive"


class SubmissionClosed(Exception):
    """The task can't take work any more: already handed in, past the deadline, or no longer active."""


class SubmissionError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("The submission has errors.")
        self.errors = errors


# ---------- Finding the task ----------

def find(db: Session, token: str) -> TaskAssignment | None:
    """The task behind a private link. Skipped tasks were never sent, so they don't exist here."""
    if not token or len(token) > 40:
        return None
    assignment = db.scalar(select(TaskAssignment).where(TaskAssignment.submission_token == token))
    if assignment is None or assignment.status in (TaskStatus.SKIPPED, TaskStatus.DRAFT):
        return None
    return assignment


def state_of(assignment: TaskAssignment, now: datetime) -> str:
    if assignment.status == TaskStatus.SUBMITTED:
        return SUBMITTED
    if assignment.status == TaskStatus.CANCELLED or assignment.application.outcome not in ON_BOARD:
        return INACTIVE
    if assignment.status == TaskStatus.NOT_SUBMITTED or now > assignment.current_deadline + GRACE:
        return CLOSED
    return OPEN


def files_for(db: Session, submission: TaskSubmission) -> list[StoredFile]:
    return list(db.scalars(select(StoredFile).where(StoredFile.task_submission_id == submission.id)
                           .order_by(StoredFile.id)))


# ---------- Checking what they send ----------

def _file_problem(upload) -> str | None:
    extension = storage.extension_of(upload.filename)
    if extension not in ALLOWED_EXTENSIONS:
        return (f"{upload.filename}: please use PDF, JPG, PNG or Word files. "
                "For videos or design files, upload them to Google Drive and paste the link instead.")
    upload.file.seek(0, 2)
    size = upload.file.tell()
    upload.file.seek(0)
    if size == 0:
        return f"{upload.filename} is empty."
    if size > MAX_FILE_BYTES:
        return f"{upload.filename} is over 10 MB. Share it as a Google Drive link instead."
    head = upload.file.read(8)
    upload.file.seek(0)
    if not storage.looks_like(extension, head):
        return f"{upload.filename} does not look like a real .{extension} file."
    return None


def _check(uploads: list, links: list[str], note: str | None) -> dict[str, str]:
    errors = {}
    if len(uploads) > MAX_FILES:
        errors["files"] = f"Upload at most {MAX_FILES} files. Put the rest in one Drive folder and share the link."
    else:
        problems = [p for p in (_file_problem(u) for u in uploads) if p]
        if problems:
            errors["files"] = " ".join(problems)
    if any(not link.startswith(("https://", "http://")) or len(link) > 500 for link in links):
        errors["links"] = "Each link must start with https:// and go on its own line."
    elif len(links) > MAX_LINKS:
        errors["links"] = f"Add at most {MAX_LINKS} links."
    if note and len(note) > 2000:
        errors["note"] = "Keep the note under 2,000 characters."
    if not uploads and not links and not errors:
        errors["work"] = "Upload at least one file or add a link to your work."
    return errors


# ---------- After it is handed in ----------

def _people_to_tell(db: Session, assignment: TaskAssignment) -> list[User]:
    people = {u.id: u for u in db.scalars(select(User).where(User.is_hiring_director.is_(True),
                                                             User.is_active.is_(True)))}
    if assignment.assigned_by_id and assignment.assigned_by_id not in people:
        sender = db.get(User, assignment.assigned_by_id)
        if sender and sender.is_active:
            people[sender.id] = sender
    return list(people.values())


def _queue_receipt(db: Session, assignment: TaskAssignment) -> None:
    application = assignment.application
    candidate, role = application.candidate, application.hiring_round.job_role
    values = {"candidate_name": candidate.full_name.split()[0], "role_title": role.title,
              "task_title": (assignment.brief_snapshot or {}).get("title", "trial task"), "company_name": "BEING."}
    template = task_service._template(db, RECEIVED_KEY, role.id)
    try:
        subject = render(template.subject if template else DEFAULT_RECEIVED_SUBJECT, values)
        body = render(template.body if template else DEFAULT_RECEIVED_BODY, values)
    except TemplateError:
        template = None
        subject, body = render(DEFAULT_RECEIVED_SUBJECT, values), render(DEFAULT_RECEIVED_BODY, values)
    db.add(EmailMessage(application=application, template=template, template_key=RECEIVED_KEY,
                        to_email=candidate.email, subject=subject, body=body,
                        status=EmailStatus.APPROVED, requires_approval=False,
                        idempotency_key=f"{RECEIVED_KEY}:assignment:{assignment.id}"))


def submit_work(db: Session, assignment: TaskAssignment, *, uploads: list, links_text: str,
                note: str | None, now: datetime | None = None) -> TaskSubmission:
    """Save the candidate's work. Everything is checked first. The caller commits."""
    now = now or now_utc()
    db.flush()
    db.refresh(assignment, with_for_update=True)  # lock the row: two tabs can't both hand in
    if state_of(assignment, now) != OPEN:
        raise SubmissionClosed()

    links = [line.strip() for line in (links_text or "").splitlines() if line.strip()]
    note = (note or "").strip() or None
    errors = _check(uploads, links, note)
    if errors:
        raise SubmissionError(errors)

    submission = TaskSubmission(assignment=assignment, links=links or None, note=note, submitted_at=now)
    db.add(submission)
    db.flush()

    uploaded: list[str] = []
    try:
        for upload in uploads:
            stored = storage.save_upload(db, upload, folder=f"tasks/assignment-{assignment.id}")
            uploaded.append(stored.path)
            stored.task_submission_id = submission.id

        assignment.status = TaskStatus.SUBMITTED
        assignment.submitted_at = now
        assignment.is_late = now > assignment.current_deadline
        task_service.cancel_pending_jobs(db, assignment)  # no more "deadline" reminders
        db.add(ScheduledJob(job_type=JobType.TASK_REVIEW_OVERDUE, run_at=now + REVIEW_WITHIN,
                            target_type="task_assignment", target_id=assignment.id,
                            dedupe_key=f"task_review_overdue:assignment:{assignment.id}"))
        _queue_receipt(db, assignment)

        application = assignment.application
        title = (assignment.brief_snapshot or {}).get("title", "Trial task")
        for person in _people_to_tell(db, assignment):
            db.add(Notification(user_id=person.id, kind="task_submitted",
                                title=f"Task submitted: {application.candidate.full_name}",
                                body=f"{title} · {application.hiring_round.job_role.title}"
                                     + (" · submitted late" if assignment.is_late else ""),
                                link=f"/applications/{application.id}#trial-task"))
        record(db, actor=None, action="task.submitted", entity_type="task_assignment",
               entity_id=assignment.id,
               after={"files": len(uploads), "links": len(links), "late": assignment.is_late})
        db.flush()
    except Exception:
        for path in uploaded:  # don't leave orphaned files behind
            try:
                storage.get_store().delete(path)
            except storage.StorageError:
                pass
        raise
    return submission

# ---------- Asking for more time (once per task) ----------

EXTENSION_CHOICES = (24, 48, 72)  # hours: 1, 2 or 3 more days


class ExtensionError(Exception):
    """An extension request that can't be made, with a message for the candidate."""


def extension_options(assignment: TaskAssignment) -> list[tuple[int, str]]:
    """[(24, '1 more day · until 06 Nov 2026, 06:00 PM (India time)'), ...]"""
    return [(hours, f"{hours // 24} more day{'s' if hours > 24 else ''} · until "
                    f"{task_service.ist_label(assignment.current_deadline + timedelta(hours=hours))}")
            for hours in EXTENSION_CHOICES]


def can_request_extension(assignment: TaskAssignment, now: datetime) -> bool:
    return (state_of(assignment, now) == OPEN and assignment.extension is None
            and now <= assignment.current_deadline)


def request_extension(db: Session, assignment: TaskAssignment, *, extra_hours: int, reason: str | None,
                      now: datetime | None = None) -> TaskExtension:
    now = now or now_utc()
    db.flush()
    db.refresh(assignment, with_for_update=True)  # lock the row: only one request can ever get in
    if state_of(assignment, now) != OPEN:
        raise SubmissionClosed()
    if assignment.extension is not None:
        raise ExtensionError("You have already asked for an extension. Only one is allowed per task.")
    if now > assignment.current_deadline:
        raise ExtensionError("The deadline has passed, so an extension can no longer be requested.")
    if extra_hours not in EXTENSION_CHOICES:
        raise ExtensionError("Choose how much more time you need.")
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise ExtensionError("Please tell us briefly why you need more time.")

    extension = TaskExtension(assignment=assignment, reason=reason[:1000],
                              requested_deadline=assignment.current_deadline + timedelta(hours=extra_hours))
    db.add(extension)
    db.flush()

    application = assignment.application
    title = (assignment.brief_snapshot or {}).get("title", "Trial task")
    days = extra_hours // 24
    for person in _people_to_tell(db, assignment):
        db.add(Notification(user_id=person.id, kind="extension_requested",
                            title=f"Extension requested: {application.candidate.full_name}",
                            body=f"{title} · wants {days} more day{'s' if days != 1 else ''}: “{reason[:120]}”",
                            link=f"/applications/{application.id}#trial-task"))
    record(db, actor=None, action="task.extension_requested", entity_type="task_assignment",
           entity_id=assignment.id, after={"requested_deadline": extension.requested_deadline.isoformat()},
           note=reason[:500])
    db.flush()
    return extension