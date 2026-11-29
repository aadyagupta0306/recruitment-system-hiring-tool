"""Sending queued emails from info@ through Gmail, with retries and a master on/off switch."""
import base64
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

import config
from models import Application, EmailMessage, Notification, StoredFile, User
from services import storage
from models.enums import EmailStatus
from services import app_settings
from services import google_calendar as google
from services.audit import record
from services.clock import now_utc

SENDING_KEY = "email_sending"
FROM_NAME = "BEING."
MAX_ATTEMPTS = 3
RETRY_AFTER = (timedelta(minutes=5), timedelta(minutes=30))  # wait after the 1st and 2nd failure

TABS = [("queued", "Queued"), ("approval", "Waiting for approval"), ("sent", "Sent"),
        ("failed", "Failed"), ("cancelled", "Cancelled")]
TAB_STATUS = {"queued": [EmailStatus.APPROVED], "approval": [EmailStatus.AWAITING_APPROVAL, EmailStatus.DRAFT],
              "sent": [EmailStatus.SENT], "failed": [EmailStatus.FAILED], "cancelled": [EmailStatus.CANCELLED]}


class MailError(ValueError):
    """Something about emails that isn't allowed, with a message for the founder."""


def _require_director(actor: User) -> None:
    if not actor.is_hiring_director:
        raise MailError("Only the Hiring Director can do this.")


# ---------- The on/off switch ----------

def sending_state(db: Session) -> dict:
    return app_settings.get(db, SENDING_KEY) or {"enabled": False}


def sending_enabled(db: Session) -> bool:
    return bool(sending_state(db).get("enabled"))


def _queued_query():
    return select(EmailMessage).where(EmailMessage.status == EmailStatus.APPROVED, EmailMessage.sent_at.is_(None))


def count_queued(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(_queued_query().subquery())) or 0


def turn_on(db: Session, actor: User, *, skip_old: bool, now: datetime | None = None) -> int:
    """Switch sending on. With skip_old, everything queued so far is cancelled (not sent). Returns how many."""
    _require_director(actor)
    now = now or now_utc()
    skipped = 0
    if skip_old:
        for email in db.scalars(_queued_query()):
            email.status = EmailStatus.CANCELLED
            email.last_error = "Skipped when email sending was switched on"
            skipped += 1
    app_settings.put(db, SENDING_KEY, {"enabled": True, "since": now.isoformat(), "by": actor.full_name}, actor)
    record(db, actor=actor, action="email.sending_on", entity_type="app_setting", entity_id=None,
           after={"skipped_old": skipped})
    db.flush()
    return skipped


def turn_off(db: Session, actor: User, now: datetime | None = None) -> None:
    _require_director(actor)
    app_settings.put(db, SENDING_KEY, {"enabled": False, "since": (now or now_utc()).isoformat(),
                                       "by": actor.full_name}, actor)
    record(db, actor=actor, action="email.sending_off", entity_type="app_setting", entity_id=None)


# ---------- Building and sending ----------

def _from_address(db: Session) -> str:
    conn = google.connection(db)
    return (conn.account_email if conn and conn.account_email else config.ALLOWED_LOGIN_EMAIL) or "info@beingcompany.in"


def build_raw(*, to: str, subject: str, body: str, from_address: str, attachments=()) -> str:
    """The email as Gmail wants it: a full message (with any attachments), base64-encoded."""
    message = MimeMessage()
    message["From"] = formataddr((FROM_NAME, from_address))
    message["To"] = to
    message["Subject"] = " ".join(subject.split())  # no line breaks in a subject
    message.set_content(body)
    for filename, data, content_type in attachments:
        maintype, _, subtype = content_type.partition("/")
        message.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=filename)
    return base64.urlsafe_b64encode(message.as_bytes()).decode()


def _attachments(db: Session, email: EmailMessage) -> list[tuple[str, bytes, str]]:
    files = []
    for file_id in email.attachment_file_ids or []:
        stored = db.get(StoredFile, file_id)
        if stored is None:
            raise ValueError("An attachment for this email is missing.")
        files.append((stored.original_filename, storage.get_store().get(stored.path), stored.content_type))
    return files


def _ready_for_retry(email: EmailMessage, now: datetime) -> bool:
    if email.attempt_count == 0:
        return True
    wait = RETRY_AFTER[min(email.attempt_count - 1, len(RETRY_AFTER) - 1)]
    return email.updated_at + wait <= now


def send_one(db: Session, email: EmailMessage, client, now: datetime | None = None) -> bool:
    """Try to send one queued email. Returns True if Gmail accepted it."""
    now = now or now_utc()
    email.attempt_count += 1
    try:
        raw = build_raw(to=email.to_email, subject=email.subject, body=email.body,
                        from_address=_from_address(db), attachments=_attachments(db, email))
        message_id = client.send_raw(raw)
    except (google.CalendarError, storage.StorageError, ValueError) as exc:
        email.last_error = str(exc)[:1000]
        if email.attempt_count >= MAX_ATTEMPTS:
            email.status = EmailStatus.FAILED
            for director in db.scalars(select(User).where(User.is_hiring_director.is_(True), User.is_active.is_(True))):
                db.add(Notification(user_id=director.id, kind="email_failed",
                                    title=f"Email failed: {email.subject[:80]}",
                                    body=f"To {email.to_email}. {email.last_error[:150]}", link=f"/emails/{email.id}"))
        db.flush()
        return False
    email.status = EmailStatus.SENT
    email.sent_at = now
    email.provider_message_id = message_id
    email.last_error = None
    db.flush()
    return True


@dataclass
class SendResult:
    sent: int = 0
    failed: int = 0
    stopped: str | None = None  # why nothing was sent, if so


def send_due(db: Session, *, limit: int = 50, now: datetime | None = None) -> SendResult:
    """Send queued emails, oldest first. Saves after each one, so one bad email never undoes the others."""
    now = now or now_utc()
    if not sending_enabled(db):
        return SendResult(stopped="Email sending is switched off.")
    client = google.client_for(db)
    if client is None:
        return SendResult(stopped="The Google account is not connected (Settings → Google Calendar).")
    result = SendResult()
    emails = list(db.scalars(_queued_query().order_by(EmailMessage.id).limit(limit)
                             .with_for_update(skip_locked=True)))
    for email in emails:
        if not _ready_for_retry(email, now):
            continue
        if send_one(db, email, client, now):
            result.sent += 1
        else:
            result.failed += 1
        db.commit()
    return result


def send_test(db: Session, actor: User, to: str) -> None:
    """Send a test email straight away (not through the queue). Raises CalendarError if Gmail refuses."""
    to = (to or "").strip()
    if "@" not in to or len(to) > 255 or any(c in to for c in "\r\n ,;"):
        raise MailError("Enter one valid email address.")
    client = google.client_for(db)
    if client is None:
        raise MailError("Connect the Google account first (Settings → Google Calendar).")
    client.send_raw(build_raw(to=to, subject="Test email from the BEING. RMS",
                              body="If you can read this, the RMS can send email from info@. 🎉\n\nTeam BEING.",
                              from_address=_from_address(db)))
    record(db, actor=actor, action="email.test_sent", entity_type="app_setting", entity_id=None, note=to)


# ---------- Founder actions on single emails ----------

def retry(db: Session, email: EmailMessage, actor: User) -> None:
    if email.status != EmailStatus.FAILED:
        raise MailError("Only a failed email can be retried.")
    email.status = EmailStatus.APPROVED
    email.attempt_count = 0
    email.last_error = None
    record(db, actor=actor, action="email.retried", entity_type="email_message", entity_id=email.id)
    db.flush()


def cancel(db: Session, email: EmailMessage, actor: User) -> None:
    if email.status not in (EmailStatus.APPROVED, EmailStatus.AWAITING_APPROVAL, EmailStatus.DRAFT):
        raise MailError("Only an email that hasn't been sent can be cancelled.")
    email.status = EmailStatus.CANCELLED
    record(db, actor=actor, action="email.cancelled", entity_type="email_message", entity_id=email.id)
    db.flush()

def approve(db: Session, emails: list[EmailMessage], actor: User, now: datetime | None = None) -> int:
    """Approve held emails so the runner sends them. Several at once share a batch id. Returns how many."""
    _require_director(actor)
    now = now or now_utc()
    waiting = [e for e in emails if e.status in (EmailStatus.AWAITING_APPROVAL, EmailStatus.DRAFT)]
    batch = uuid.uuid4().hex if len(waiting) > 1 else None
    for email in waiting:
        email.status = EmailStatus.APPROVED
        email.requires_approval = True
        email.approved_by_id = actor.id
        email.approved_at = now
        email.batch_id = batch
    if waiting:
        record(db, actor=actor, action="email.approved", entity_type="email_message",
               entity_id=waiting[0].id if len(waiting) == 1 else None, note=f"{len(waiting)} email(s)")
    db.flush()
    return len(waiting)


def update_text(db: Session, email: EmailMessage, actor: User, subject: str, body: str) -> None:
    """Change the wording of a held email before approving it."""
    _require_director(actor)
    if email.status not in (EmailStatus.AWAITING_APPROVAL, EmailStatus.DRAFT):
        raise MailError("Only an email waiting for approval can be edited.")
    subject, body = " ".join((subject or "").split()), (body or "").strip()
    if not subject or len(subject) > 300:
        raise MailError("The subject must be between 1 and 300 characters.")
    if not body or len(body) > 20000:
        raise MailError("The email can't be empty (and must be under 20,000 characters).")
    email.subject, email.body = subject, body
    record(db, actor=actor, action="email.edited", entity_type="email_message", entity_id=email.id)
    db.flush()
    
# ---------- Lists ----------

def list_emails(db: Session, tab: str, limit: int = 200) -> list[EmailMessage]:
    newest_first = tab in ("sent", "cancelled")
    query = (select(EmailMessage).where(EmailMessage.status.in_(TAB_STATUS[tab]))
             .options(selectinload(EmailMessage.application).selectinload(Application.candidate))
             .order_by(EmailMessage.id.desc() if newest_first else EmailMessage.id).limit(limit))
    return list(db.scalars(query))


def counts(db: Session) -> dict[str, int]:
    rows = dict(db.execute(select(EmailMessage.status, func.count()).group_by(EmailMessage.status)).all())
    return {tab: sum(rows.get(s, 0) for s in statuses) for tab, statuses in TAB_STATUS.items()}