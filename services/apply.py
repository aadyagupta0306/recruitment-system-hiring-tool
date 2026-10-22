"""The public application page: whether a round is taking applications, and checking answers."""
import math
import re
from datetime import date
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import HiringRound, Question
from models.enums import QuestionType, RecordStatus, SystemField
from services import forms
from services.clock import now_utc
from services.forms import FILE_EXTENSIONS
from services import storage

T = QuestionType
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_PATTERN = re.compile(r"^\+?\d{10,15}$")
TEXT_LIMITS = {T.SHORT_TEXT: 300, T.LONG_TEXT: 5000}
REQUIRED_MESSAGE = "This question is required."

# Shown to founders in the builder's Share card
AVAILABILITY_NOTES = {
    "open": "Accepting applications now.",
    "not_open": "Not accepting yet. The role and the round must be open, and the form published.",
    "not_yet": "The round's opening date hasn't arrived yet.",
    "closed": "The round's closing date has passed.",
    "form_closed": "The form is closed, so the link isn't accepting applications.",
}


# ---------- Who can apply ----------

def find_round(db: Session, token: str) -> HiringRound | None:
    return db.scalar(select(HiringRound).where(HiringRound.public_token == token))


def availability(db: Session, hiring_round: HiringRound, now=None):
    """Returns (accepting?, reason, live version).
    Reason is None, 'closed', 'form_closed', 'not_open' or 'not_yet'."""
    now = now or now_utc()
    form = forms.get_form(db, hiring_round)
    live = forms.published_version(form) if form else None

    if hiring_round.closes_at and now > hiring_round.closes_at:
        return False, "closed", live
    if live is None and form is not None and forms.closed_version(form) is not None:
        return False, "form_closed", None
    if (live is None or hiring_round.status != RecordStatus.OPEN
            or hiring_round.job_role.status != RecordStatus.OPEN):
        return False, "not_open", live
    if hiring_round.opens_at and now < hiring_round.opens_at:
        return False, "not_yet", live
    return True, None, live


# ---------- Files ----------

def allowed_extensions(question: Question) -> list[str]:
    kinds = (question.settings or {}).get("allowed_types", ["pdf"])
    return [ext for kind in kinds for ext in FILE_EXTENSIONS.get(kind, [])]


def accept_attribute(question: Question) -> str:
    """For <input type="file" accept="...">, so phones only offer the right files."""
    if question.question_type != T.FILE_UPLOAD:
        return ""
    return ",".join("." + ext for ext in allowed_extensions(question))


def _has_file(value) -> bool:
    return bool(getattr(value, "filename", None))


def _upload_size(upload) -> int:
    if upload.size is not None:
        return upload.size
    position = upload.file.tell()
    upload.file.seek(0, 2)
    size = upload.file.tell()
    upload.file.seek(position)
    return size


# ---------- Checking answers ----------

def _raw(question: Question, form_data):
    name = f"q{question.id}"
    if question.question_type == T.CHECKBOXES:
        return form_data.getlist(name)
    value = form_data.get(name)
    if question.question_type == T.FILE_UPLOAD:
        return value
    return value if isinstance(value, str) else ""


def _check(question: Question, raw):
    """Returns (clean value, error message). Only one of them is set."""
    t = question.question_type
    optional_blank = (None, REQUIRED_MESSAGE if question.is_required else None)
    valid_choices = {o["value"] for o in (question.options or [])}

    if t == T.CHECKBOXES:
        chosen = [v for v in raw if v]
        if not chosen:
            return optional_blank
        if any(v not in valid_choices for v in chosen):
            return None, "Choose from the options shown."
        return chosen, None

    if t == T.FILE_UPLOAD:
        if not _has_file(raw):
            return optional_blank
        allowed = allowed_extensions(question)
        extension = raw.filename.rsplit(".", 1)[-1].lower() if "." in raw.filename else ""
        if extension not in allowed:
            return None, f"Upload a {', '.join('.' + e for e in allowed)} file."
        size = _upload_size(raw)
        max_mb = (question.settings or {}).get("max_size_mb", 10)
        if size == 0:
            return None, "That file is empty."
        if size > max_mb * 1024 * 1024:
            return None, f"Keep the file under {max_mb} MB."
        raw.file.seek(0)
        head = raw.file.read(8)
        raw.file.seek(0)
        if not storage.looks_like(extension, head):
            return None, f"This file does not look like a real .{extension} file. Please upload the original."
        return raw, None

    text = raw.strip()
    if not text:
        return optional_blank
    if t in TEXT_LIMITS and len(text) > TEXT_LIMITS[t]:
        return None, f"Keep this under {TEXT_LIMITS[t]:,} characters."

    if t == T.EMAIL:
        text = text.lower()
        if len(text) > 255 or not EMAIL_PATTERN.match(text):
            return None, "Enter a valid email address."
    elif t == T.PHONE:
        compact = re.sub(r"[\s\-().]", "", text)
        if not PHONE_PATTERN.match(compact):
            return None, "Enter a valid phone number."
        text = compact
    elif t == T.LINK:
        if not re.match(r"^https?://", text, re.IGNORECASE):
            text = "https://" + text  # people often type "behance.net/name"
        host = urlparse(text).netloc
        if " " in text or "." not in host or len(text) > 500:
            return None, "Enter a valid link, e.g. https://behance.net/yourname"
    elif t == T.NUMBER:
        try:
            number = float(text.replace(",", ""))
        except ValueError:
            return None, "Enter a number."
        if not math.isfinite(number):
            return None, "Enter a number."
        return (int(number) if number.is_integer() else number), None
    elif t == T.DATE:
        try:
            text = date.fromisoformat(text).isoformat()
        except ValueError:
            return None, "Enter a valid date."
    elif t in (T.MULTIPLE_CHOICE, T.DROPDOWN):
        if text not in valid_choices:
            return None, "Choose from the options shown."
    return text, None


def validate_answers(questions: list[Question], form_data) -> tuple[dict, dict]:
    """Returns (clean answers by question id, error messages by question id)."""
    clean, errors = {}, {}
    for question in questions:
        value, error = _check(question, _raw(question, form_data))
        if error:
            errors[question.id] = error
        elif value is not None:
            clean[question.id] = value
    return clean, errors


def typed_values(questions: list[Question], form_data) -> dict:
    """What the candidate typed, to refill the page after an error. Files can't be refilled."""
    return {q.id: _raw(q, form_data) for q in questions if q.question_type != T.FILE_UPLOAD}


def answer_for(clean: dict, questions: list[Question], key: SystemField):
    question = next((q for q in questions if q.system_key == key), None)
    return clean.get(question.id) if question else None