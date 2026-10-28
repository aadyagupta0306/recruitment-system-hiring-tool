"""The trial-task brief library.

A brief is either written in the system or uploaded as a PDF (e.g. from Google Docs).
Either way, the fields the system acts on are always filled in here, and the Hiring
Director approves the brief before it can be sent to anyone.
"""
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import JobRole, Notification, TaskBrief, User
from models.enums import TaskBriefStatus
from services import storage
from services.audit import record
from services.clock import now_utc

WRITTEN, PDF = "written", "pdf"
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_LINKS = 10

STATUS_LABELS = {
    TaskBriefStatus.DRAFT: "Draft",
    TaskBriefStatus.PENDING_APPROVAL: "Waiting for approval",
    TaskBriefStatus.APPROVED: "Approved",
    TaskBriefStatus.ARCHIVED: "Archived",
}


class BriefError(Exception):
    """An action that isn't allowed right now (wrong status or not the Hiring Director)."""


class BriefValidationError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("The brief has errors.")
        self.errors = errors


# ---------- Small helpers ----------

def _text(value) -> str | None:
    value = (value or "").strip() if isinstance(value, str) else ""
    return value or None


def _whole(value: str | None, low: int, high: int) -> int | None:
    if value is None or not value.isdigit():
        return None
    number = int(value)
    return number if low <= number <= high else None


def time_label(hours: int) -> str:
    """48 -> '2 days', 36 -> '36 hours'."""
    if hours % 24 == 0:
        days = hours // 24
        return f"{days} day{'s' if days != 1 else ''}"
    return f"{hours} hours"


def pdf_problem(upload) -> str | None:
    """Why this upload can't be the instructions PDF, or None if it's fine."""
    if storage.extension_of(upload.filename) != "pdf":
        return "The instructions must be a PDF. In Google Docs: File, Download, PDF document."
    upload.file.seek(0, 2)
    size = upload.file.tell()
    upload.file.seek(0)
    if size == 0:
        return "That PDF is empty."
    if size > MAX_PDF_BYTES:
        return "The PDF must be under 10 MB."
    head = upload.file.read(8)
    upload.file.seek(0)
    if not storage.looks_like("pdf", head):
        return "That file is not a real PDF."
    return None


# ---------- Reading the form ----------

@dataclass
class BriefInput:
    job_role_id: int | None
    title: str | None
    mode: str
    deliverables: str | None
    context: str | None
    format_specs: str | None
    evaluation_criteria: str | None
    submission_instructions: str | None
    deadline_hours: str | None
    is_paid: bool
    payment_amount: str | None
    payment_note: str | None
    involves_client_work: bool
    contact_user_id: int | None
    reference_links: list[str]

    @classmethod
    def from_form(cls, form) -> "BriefInput":
        def number(name):
            value = _text(form.get(name))
            return int(value) if value and value.isdigit() else None

        links = form.get("reference_links") or ""
        return cls(
            job_role_id=number("job_role_id"),
            title=_text(form.get("title")),
            mode=PDF if form.get("mode") == PDF else WRITTEN,
            deliverables=_text(form.get("deliverables")),
            context=_text(form.get("context")),
            format_specs=_text(form.get("format_specs")),
            evaluation_criteria=_text(form.get("evaluation_criteria")),
            submission_instructions=_text(form.get("submission_instructions")),
            deadline_hours=_text(form.get("deadline_hours")),
            is_paid=form.get("is_paid") == "on",
            payment_amount=_text(form.get("payment_amount")),
            payment_note=_text(form.get("payment_note")),
            involves_client_work=form.get("involves_client_work") == "on",
            contact_user_id=number("contact_user_id"),
            reference_links=[line.strip() for line in links.splitlines() if line.strip()],
        )


def validate(db: Session, data: BriefInput, pdf=None, existing: TaskBrief | None = None) -> dict[str, str]:
    errors = {}
    if not data.title:
        errors["title"] = "Give the brief a title."
    elif len(data.title) > 200:
        errors["title"] = "Keep the title under 200 characters."
    if data.job_role_id is None or db.get(JobRole, data.job_role_id) is None:
        errors["job_role_id"] = "Choose the job role this brief is for."
    if not data.deliverables:
        errors["deliverables"] = "Say what the candidate must hand in."
    if _whole(data.deadline_hours, 1, 720) is None:
        errors["deadline_hours"] = "Enter the hours allowed, between 1 and 720 (30 days)."

    if data.mode == WRITTEN and not data.context:
        errors["context"] = "Write the brief, or switch to uploading a PDF."
    if data.mode == PDF:
        if pdf is not None:
            problem = pdf_problem(pdf)
            if problem:
                errors["instructions_pdf"] = problem
        elif existing is None or existing.instructions_file_id is None:
            errors["instructions_pdf"] = "Upload the instructions PDF."

    if data.involves_client_work and not data.is_paid:
        errors["is_paid"] = "Tasks that use real client work must be paid (SOP rule)."
    if data.is_paid and _whole(data.payment_amount, 1, 10_000_000) is None:
        errors["payment_amount"] = "Enter the payment amount in rupees."
    if data.payment_note and len(data.payment_note) > 200:
        errors["payment_note"] = "Keep the payment note under 200 characters."

    if any(not link.startswith(("https://", "http://")) or len(link) > 500 for link in data.reference_links):
        errors["reference_links"] = "Each link must start with https:// and go on its own line."
    elif len(data.reference_links) > MAX_LINKS:
        errors["reference_links"] = f"Add at most {MAX_LINKS} links. Put the rest in one Drive folder."

    if data.contact_user_id is not None and db.get(User, data.contact_user_id) is None:
        errors["contact_user_id"] = "Choose a contact person from the list."
    return errors


def _apply(brief: TaskBrief, data: BriefInput) -> None:
    brief.job_role_id = data.job_role_id
    brief.title = data.title
    brief.deliverables = data.deliverables
    brief.context = data.context
    brief.format_specs = data.format_specs
    brief.evaluation_criteria = data.evaluation_criteria
    brief.submission_instructions = data.submission_instructions
    brief.default_deadline_hours = int(data.deadline_hours)
    brief.is_paid = data.is_paid
    brief.payment_amount = int(data.payment_amount) if data.is_paid else None
    brief.payment_note = data.payment_note if data.is_paid else None
    brief.involves_client_work = data.involves_client_work
    brief.contact_user_id = data.contact_user_id
    brief.reference_links = data.reference_links or None
    if data.mode == WRITTEN:
        brief.instructions_file = None  # the old PDF stays in storage for history


def _attach_pdf(db: Session, brief: TaskBrief, pdf, actor: User) -> None:
    stored = storage.save_upload(db, pdf, folder=f"task-briefs/{brief.id}", uploaded_by=actor)
    brief.instructions_file = stored


def _notify(db: Session, users, *, kind: str, title: str, body: str, link: str) -> None:
    for person in users:
        db.add(Notification(user_id=person.id, kind=kind, title=title, body=body, link=link))


def _require_director(actor: User) -> None:
    if not actor.is_hiring_director:
        raise BriefError("Only the Hiring Director can do this.")


# ---------- Creating and editing ----------

def create_brief(db: Session, data: BriefInput, actor: User, pdf=None) -> TaskBrief:
    errors = validate(db, data, pdf)
    if errors:
        raise BriefValidationError(errors)
    brief = TaskBrief(status=TaskBriefStatus.DRAFT, created_by_id=actor.id)
    _apply(brief, data)
    db.add(brief)
    db.flush()
    if data.mode == PDF and pdf is not None:
        _attach_pdf(db, brief, pdf, actor)
    record(db, actor=actor, action="task_brief.created", entity_type="task_brief", entity_id=brief.id,
           note=brief.title)
    db.flush()
    return brief


def update_brief(db: Session, brief: TaskBrief, data: BriefInput, actor: User, pdf=None) -> bool:
    """Save changes. Returns True if the brief lost its approval and must be approved again."""
    if brief.status == TaskBriefStatus.ARCHIVED:
        raise BriefError("Restore this brief before editing it.")
    errors = validate(db, data, pdf, existing=brief)
    if errors:
        raise BriefValidationError(errors)
    _apply(brief, data)
    if data.mode == PDF and pdf is not None:
        _attach_pdf(db, brief, pdf, actor)
    lost_approval = brief.status == TaskBriefStatus.APPROVED
    if lost_approval:
        brief.status = TaskBriefStatus.DRAFT
        brief.approved_by_id = None
        brief.approved_at = None
    record(db, actor=actor, action="task_brief.updated", entity_type="task_brief", entity_id=brief.id,
           note="Approval removed: needs approving again" if lost_approval else None)
    db.flush()
    return lost_approval


# ---------- Approval ----------

def submit_for_approval(db: Session, brief: TaskBrief, actor: User) -> None:
    if brief.status != TaskBriefStatus.DRAFT:
        raise BriefError("Only a draft can be sent for approval.")
    brief.status = TaskBriefStatus.PENDING_APPROVAL
    directors = db.scalars(select(User).where(User.is_hiring_director.is_(True), User.id != actor.id)).all()
    _notify(db, directors, kind="brief_approval", title=f"Brief waiting for approval: {brief.title}",
            body=f"For {brief.job_role.title}.", link=f"/briefs/{brief.id}")
    record(db, actor=actor, action="task_brief.submitted", entity_type="task_brief", entity_id=brief.id)
    db.flush()


def approve(db: Session, brief: TaskBrief, actor: User) -> None:
    _require_director(actor)
    if brief.status not in (TaskBriefStatus.DRAFT, TaskBriefStatus.PENDING_APPROVAL):
        raise BriefError("Only a draft or a brief waiting for approval can be approved.")
    brief.status = TaskBriefStatus.APPROVED
    brief.approved_by_id = actor.id
    brief.approved_at = now_utc()
    if brief.created_by_id and brief.created_by_id != actor.id:
        _notify(db, [brief.created_by], kind="brief_approved", title=f"Brief approved: {brief.title}",
                body="It can now be sent to candidates.", link=f"/briefs/{brief.id}")
    record(db, actor=actor, action="task_brief.approved", entity_type="task_brief", entity_id=brief.id)
    db.flush()


def send_back(db: Session, brief: TaskBrief, actor: User, note: str | None = None) -> None:
    _require_director(actor)
    if brief.status != TaskBriefStatus.PENDING_APPROVAL:
        raise BriefError("Only a brief waiting for approval can be sent back.")
    note = _text(note)
    brief.status = TaskBriefStatus.DRAFT
    if brief.created_by_id and brief.created_by_id != actor.id:
        _notify(db, [brief.created_by], kind="brief_sent_back", title=f"Brief sent back: {brief.title}",
                body=note or "Open it to see what needs changing.", link=f"/briefs/{brief.id}")
    record(db, actor=actor, action="task_brief.sent_back", entity_type="task_brief", entity_id=brief.id, note=note)
    db.flush()


def archive(db: Session, brief: TaskBrief, actor: User) -> None:
    _require_director(actor)
    if brief.status == TaskBriefStatus.ARCHIVED:
        raise BriefError("This brief is already archived.")
    brief.status = TaskBriefStatus.ARCHIVED
    record(db, actor=actor, action="task_brief.archived", entity_type="task_brief", entity_id=brief.id)
    db.flush()


def restore(db: Session, brief: TaskBrief, actor: User) -> None:
    _require_director(actor)
    if brief.status != TaskBriefStatus.ARCHIVED:
        raise BriefError("Only an archived brief can be restored.")
    brief.status = TaskBriefStatus.DRAFT
    brief.approved_by_id = None
    brief.approved_at = None
    record(db, actor=actor, action="task_brief.restored", entity_type="task_brief", entity_id=brief.id)
    db.flush()


# ---------- Lists ----------

def list_briefs(db: Session, status: str | None = None) -> list[TaskBrief]:
    """Briefs sorted by role then title. No status = everything except archived."""
    query = (select(TaskBrief).join(TaskBrief.job_role)
             .options(selectinload(TaskBrief.job_role)))
    if status in {s.value for s in TaskBriefStatus}:
        query = query.where(TaskBrief.status == TaskBriefStatus(status))
    else:
        query = query.where(TaskBrief.status != TaskBriefStatus.ARCHIVED)
    return list(db.scalars(query.order_by(JobRole.title, TaskBrief.title, TaskBrief.id)))


def count_waiting(db: Session) -> int:
    return db.scalar(select(func.count(TaskBrief.id))
                     .where(TaskBrief.status == TaskBriefStatus.PENDING_APPROVAL)) or 0