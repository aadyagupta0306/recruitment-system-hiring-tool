"""Every email the RMS sends: built-in wording, allowed placeholders, sample values,
and editing the custom templates (Settings → Email templates)."""
import re
from dataclasses import dataclass
from services.email_templates import PLACEHOLDER, TemplateError, find_placeholders, render
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import EmailTemplate, JobRole, User
from services import applications, decision_emails, interviews, jobs, offers, task_portal, tasks
from services.audit import record


@dataclass(frozen=True)
class EmailKind:
    key: str
    name: str
    when: str
    subject: str           # built-in wording
    body: str
    placeholders: dict     # name -> what it means
    needs_approval: bool = False


MEANING = {
    "candidate_name": "Their first name",
    "role_title": "The job role, e.g. Graphic Designer",
    "round_name": "The hiring round's name",
    "response_days": "Working days you promise to reply within",
    "task_title": "The trial task's title",
    "task_link": "Their private task page",
    "deadline": "The task deadline (India time)",
    "task_deadline": "The task deadline (India time)",
    "interview_title": "e.g. Interview 1",
    "duration": "Interview length in minutes",
    "booking_link": "Their private interview page",
    "interview_time": "Interview date and time (India time)",
    "meeting_link": "The Google Meet (or other) link",
    "compensation": "The pay on the offer",
    "start_date": "The start date",
    "terms": "The terms on the offer",
    "response_deadline": "The reply-by date and time",
    "contract_line": "A sentence about the attached contract (empty if none)",
    "company_name": "BEING.",
}

SAMPLE = {
    "candidate_name": "Aadya", "role_title": "Graphic Designer", "round_name": "GD - Nov26", "response_days": 5,
    "task_title": "Instagram carousel for a coffee brand",
    "task_link": "https://being-rms.onrender.com/task/sample-link",
    "deadline": "Tue, 02 Dec 2026, 06:00 PM (India time)",
    "task_deadline": "Tue, 02 Dec 2026, 06:00 PM (India time)",
    "interview_title": "Interview 1", "duration": 30,
    "booking_link": "https://being-rms.onrender.com/interview/sample-link",
    "interview_time": "Wed, 03 Dec 2026, 04:00 PM (India time)",
    "meeting_link": "https://meet.google.com/abc-defg-hij",
    "compensation": "₹15,000 per month", "start_date": "15 December 2026",
    "terms": "3-month remote internship, paid per piece.",
    "response_deadline": "Fri, 05 Dec 2026, 06:00 PM (India time)",
    "contract_line": "Your contract is attached to this email. Please read it, sign it and send it back by replying to this email.",
    "company_name": "BEING.",
}


def _uses(*names: str) -> dict:
    return {n: MEANING[n] for n in ("candidate_name", "role_title", *names, "company_name")}


KINDS = [
    EmailKind("application_received", "Application received", "Right after someone applies",
              applications.DEFAULT_ACK_SUBJECT, applications.DEFAULT_ACK_BODY, _uses("round_name", "response_days")),
    EmailKind("task_invitation", "Trial task invitation", "When a founder sends a task",
              tasks.DEFAULT_INVITE_SUBJECT, tasks.DEFAULT_INVITE_BODY, _uses("task_title", "task_link", "deadline")),
    EmailKind("task_reminder", "Task due soon", "6 hours before a task deadline",
              jobs.TASK_REMINDER_SUBJECT, jobs.TASK_REMINDER_BODY, _uses("task_title", "task_deadline", "task_link")),
    EmailKind("task_received", "Task received", "When they hand in their work",
              task_portal.DEFAULT_RECEIVED_SUBJECT, task_portal.DEFAULT_RECEIVED_BODY, _uses("task_title")),
    EmailKind("task_extension_approved", "Extension approved", "When the Hiring Director approves more time",
              tasks.DEFAULT_EXT_APPROVED_SUBJECT, tasks.DEFAULT_EXT_APPROVED_BODY,
              _uses("task_title", "task_link", "deadline")),
    EmailKind("task_extension_declined", "Extension declined", "When the Hiring Director declines more time",
              tasks.DEFAULT_EXT_DECLINED_SUBJECT, tasks.DEFAULT_EXT_DECLINED_BODY,
              _uses("task_title", "task_link", "deadline")),
    EmailKind("interview_invitation", "Pick an interview time", "When you offer interview slots",
              interviews.DEFAULT_INVITE_SUBJECT, interviews.DEFAULT_INVITE_BODY,
              _uses("interview_title", "duration", "booking_link", "meeting_link")),
    EmailKind("interview_scheduled", "Interview confirmed",
              "When a time is set, if Google Calendar isn't connected (otherwise Google sends the invite)",
              interviews.DEFAULT_SCHEDULED_SUBJECT, interviews.DEFAULT_SCHEDULED_BODY,
              _uses("interview_title", "duration", "interview_time", "meeting_link", "booking_link")),
    EmailKind("interview_reminder", "Interview reminder", "24 hours and 1 hour before an interview",
              jobs.INTERVIEW_REMINDER_SUBJECT, jobs.INTERVIEW_REMINDER_BODY,
              _uses("interview_time", "meeting_link", "booking_link")),
    EmailKind("offer_letter", "Offer letter", "When an approved offer is sent (Ishaan already approved it)",
              offers.DEFAULT_SUBJECT, offers.DEFAULT_BODY,
              _uses("compensation", "start_date", "terms", "response_deadline", "contract_line")),
    EmailKind("rejection", "Rejection", "When you reject someone and leave 'Send them an email' ticked",
              decision_emails.REJECTION_SUBJECT, decision_emails.REJECTION_BODY, _uses(), needs_approval=True),
    EmailKind("talent_pool", "Talent pool", "When you move someone to the talent pool and leave 'Send them an email' ticked",
              decision_emails.TALENT_POOL_SUBJECT, decision_emails.TALENT_POOL_BODY, _uses(), needs_approval=True),
]
KIND_BY_KEY = {k.key: k for k in KINDS}

# ---------- Plain words instead of {{placeholders}} ----------

LABELS = {
    "candidate_name": "First name", "role_title": "Role", "round_name": "Round name",
    "response_days": "Reply within days", "task_title": "Task title", "task_link": "Task link",
    "deadline": "Deadline", "task_deadline": "Deadline", "interview_title": "Interview name",
    "duration": "Interview minutes", "booking_link": "Interview page link", "interview_time": "Interview time",
    "meeting_link": "Meeting link", "compensation": "Pay", "start_date": "Start date", "terms": "Terms",
    "response_deadline": "Reply by", "contract_line": "Contract note", "company_name": "Company name",
}
BRACKET = re.compile(r"\[([^\[\]\n]{1,40})\]")


def labels_for(kind: EmailKind) -> list[tuple[str, str]]:
    """[("First name", "Their first name"), ...] for the buttons under the editor."""
    return [(LABELS[name], meaning) for name, meaning in kind.placeholders.items()]


def to_friendly(text: str) -> str:
    """'Hi {{candidate_name}}' -> 'Hi [First name]'"""
    return PLACEHOLDER.sub(lambda m: f"[{LABELS.get(m.group(1), m.group(1))}]", text)


def from_friendly(kind: EmailKind, text: str) -> tuple[str, list[str]]:
    """'Hi [First name]' -> 'Hi {{candidate_name}}'. Also returns bracket words this email can't use."""
    allowed = {LABELS[name].lower(): name for name in kind.placeholders}
    known = {label.lower() for label in LABELS.values()}
    not_allowed: list[str] = []

    def swap(match):
        word = match.group(1).strip()
        if word.lower() in allowed:
            return "{{" + allowed[word.lower()] + "}}"
        if word.lower() in known:
            not_allowed.append(word)
        return match.group(0)  # anything else in brackets stays as normal text

    return BRACKET.sub(swap, text), not_allowed


class TemplateSaveError(ValueError):
    def __init__(self, errors: dict[str, str]):
        super().__init__("The template has errors.")
        self.errors = errors


# ---------- Reading ----------

def _row(db: Session, key: str, role_id: int | None) -> EmailTemplate | None:
    role = EmailTemplate.job_role_id == role_id if role_id is not None else EmailTemplate.job_role_id.is_(None)
    return db.scalar(select(EmailTemplate).where(EmailTemplate.key == key, role))


def current(db: Session, kind: EmailKind, role_id: int | None) -> dict:
    """What the editor should show for this email (and role)."""
    role_row = _row(db, kind.key, role_id) if role_id is not None else None
    default_row = _row(db, kind.key, None)
    row = role_row if role_row is not None and role_row.is_active else (
        default_row if default_row is not None and default_row.is_active else None)
    source = "role" if row is not None and row is role_row else "all" if row is not None else "standard"
    return {"subject": row.subject if row else kind.subject, "body": row.body if row else kind.body,
            "needs_approval": row.requires_approval if row else kind.needs_approval, "source": source}


def overview(db: Session) -> list[dict]:
    """One line per email for the list page."""
    rows = db.scalars(select(EmailTemplate).where(EmailTemplate.is_active.is_(True))).all()
    lines = []
    for kind in KINDS:
        mine = [r for r in rows if r.key == kind.key]
        default = next((r for r in mine if r.job_role_id is None), None)
        lines.append({"kind": kind, "custom": default is not None,
                      "needs_approval": default.requires_approval if default else kind.needs_approval,
                      "role_versions": sum(1 for r in mine if r.job_role_id is not None)})
    return lines


# ---------- Checking and previewing ----------

def check(kind: EmailKind, subject: str, body: str) -> dict[str, str]:
    errors = {}
    if not subject.strip():
        errors["subject"] = "Write a subject."
    elif len(subject) > 300:
        errors["subject"] = "Keep the subject under 300 characters."
    if not body.strip():
        errors["body"] = "Write the email."
    elif len(body) > 10000:
        errors["body"] = "Keep the email under 10,000 characters."
    unknown = (find_placeholders(subject) | find_placeholders(body)) - kind.placeholders.keys()
    if unknown:
        errors["placeholders"] = ("This email can't use " + ", ".join("{{" + u + "}}" for u in sorted(unknown))
                                  + ". Use the chips below the editor.")
    return errors


def preview(kind: EmailKind, subject: str, body: str) -> tuple[str, str]:
    """The email filled with sample values. Raises TemplateError if it can't be filled."""
    values = {name: SAMPLE[name] for name in kind.placeholders}
    return render(subject, values), render(body, values)


# ---------- Saving ----------

def _require_director(actor: User) -> None:
    if not actor.is_hiring_director:
        raise TemplateSaveError({"form": "Only the Hiring Director can change email templates."})


def save(db: Session, kind: EmailKind, actor: User, *, role_id: int | None, subject: str, body: str,
         needs_approval: bool) -> EmailTemplate:
    _require_director(actor)
    subject, body = subject.strip(), body.strip()
    errors = check(kind, subject, body)
    if role_id is not None and db.get(JobRole, role_id) is None:
        errors["form"] = "That job role doesn't exist."
    if errors:
        raise TemplateSaveError(errors)
    row = _row(db, kind.key, role_id) or EmailTemplate(key=kind.key, job_role_id=role_id)
    row.name, row.subject, row.body = kind.name, subject, body
    row.requires_approval, row.is_active, row.updated_by_id = needs_approval, True, actor.id
    db.add(row)
    db.flush()
    record(db, actor=actor, action="email_template.saved", entity_type="email_template", entity_id=row.id,
           after={"key": kind.key, "role_id": role_id, "needs_approval": needs_approval})
    return row


def reset(db: Session, kind: EmailKind, actor: User, *, role_id: int | None) -> None:
    """Go back to the standard wording (or, for a role, to the 'all roles' version)."""
    _require_director(actor)
    row = _row(db, kind.key, role_id)
    if row is not None and row.is_active:
        row.is_active = False  # kept (old emails point at it), just not used any more
        row.updated_by_id = actor.id
        record(db, actor=actor, action="email_template.reset", entity_type="email_template", entity_id=row.id)
        db.flush()


def roles(db: Session) -> list[JobRole]:
    return list(db.scalars(select(JobRole).order_by(JobRole.title)))