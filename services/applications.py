"""Saving a submitted application: candidate, application, answers, files, flags and the acknowledgement email."""
from dataclasses import dataclass

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from models import (Answer, Application, Candidate, DuplicateFlag, EmailMessage, EmailTemplate,
                    FormVersion, HiringRound, Notification, Question, StageChange, User)
from models.enums import ApplicationOutcome, DuplicateMatchReason, EmailStatus, QuestionType, SystemField
from services import forms, storage
from services.audit import record
from services.clock import now_utc
from services.email_templates import TemplateError, render

S = SystemField
ACK_KEY = "application_received"
DEFAULT_ACK_SUBJECT = "We've received your application for {{role_title}}"
DEFAULT_ACK_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Thanks for applying for the {{role_title}} role at BEING. We've received your application "
    "and will get back to you within {{response_days}} working days.\n\n"
    "Team BEING."
)


class AlreadyApplied(Exception):
    """This person has already applied to this round."""


@dataclass
class SubmissionResult:
    application: Application
    is_repeat: bool
    phone_matches: list[Candidate]
    uploaded_paths: list[str]


# ---------- Small helpers ----------

def _system_answers(clean: dict, questions: list[Question]) -> dict:
    return {q.system_key: clean.get(q.id) for q in questions if q.system_key is not None}


def _as_int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _first_stage(hiring_round: HiringRound):
    return min(hiring_round.stages, key=lambda s: s.position) if hiring_round.stages else None


def _hiring_directors(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.is_hiring_director.is_(True), User.is_active.is_(True))))


def _already_flagged(db: Session, a: Candidate, b: Candidate) -> bool:
    return db.scalar(select(DuplicateFlag.id).where(or_(
        and_(DuplicateFlag.candidate_id == a.id, DuplicateFlag.matched_candidate_id == b.id),
        and_(DuplicateFlag.candidate_id == b.id, DuplicateFlag.matched_candidate_id == a.id),
    ))) is not None


# ---------- The acknowledgement email ----------

def _ack_template(db: Session, role_id: int):
    """The role's own template if it has one, otherwise the default one (both set up in Phase 7)."""
    active = EmailTemplate.is_active.is_(True)
    return (db.scalar(select(EmailTemplate).where(EmailTemplate.key == ACK_KEY, EmailTemplate.job_role_id == role_id, active))
            or db.scalar(select(EmailTemplate).where(EmailTemplate.key == ACK_KEY, EmailTemplate.job_role_id.is_(None), active)))


def queue_acknowledgement(db: Session, application: Application) -> EmailMessage:
    """Queue the automatic 'we got your application' email. It's sent in Phase 7."""
    hiring_round, candidate = application.hiring_round, application.candidate
    values = {
        "candidate_name": candidate.full_name.split()[0],
        "role_title": hiring_round.job_role.title,
        "round_name": hiring_round.name,
        "response_days": hiring_round.response_days,
        "company_name": "BEING.",
    }
    template = _ack_template(db, hiring_round.job_role_id)
    try:
        subject = render(template.subject if template else DEFAULT_ACK_SUBJECT, values)
        body = render(template.body if template else DEFAULT_ACK_BODY, values)
    except TemplateError:  # a custom template used a placeholder we don't have here
        template = None
        subject, body = render(DEFAULT_ACK_SUBJECT, values), render(DEFAULT_ACK_BODY, values)

    email = EmailMessage(
        application=application, template=template, template_key=ACK_KEY,
        to_email=candidate.email, subject=subject, body=body,
        status=EmailStatus.APPROVED, requires_approval=False,  # automatic email, no approval needed
        idempotency_key=f"{ACK_KEY}:application:{application.id}",
    )
    db.add(email)
    return email


# ---------- Submitting ----------

def submit_application(db: Session, hiring_round: HiringRound, version: FormVersion, clean: dict,
                       *, questions: list[Question] | None = None) -> SubmissionResult:
    """Save a checked submission. The caller commits."""
    questions = questions or forms.ordered_questions(version)
    answers = _system_answers(clean, questions)
    email = answers[S.EMAIL]
    name = answers[S.FULL_NAME][:150]
    phone = answers[S.PHONE]

    # 1. The person: matched by email
    candidate = db.scalar(select(Candidate).where(Candidate.email == email))
    if candidate is None:
        candidate = Candidate(full_name=name, email=email, phone=phone)
        db.add(candidate)
        db.flush()
        previous = []
    else:
        already = db.scalar(select(Application.id).where(
            Application.candidate_id == candidate.id, Application.hiring_round_id == hiring_round.id))
        if already is not None:
            raise AlreadyApplied()
        previous = list(db.scalars(select(Application).where(Application.candidate_id == candidate.id)))
        candidate.full_name, candidate.phone = name, phone  # keep their latest details

    # 2. Same phone, different email: flag it for HR, never merge automatically
    phone_matches = list(db.scalars(select(Candidate).where(Candidate.phone == phone, Candidate.id != candidate.id)))
    for other in phone_matches:
        if not _already_flagged(db, candidate, other):
            db.add(DuplicateFlag(candidate=candidate, matched_candidate=other,
                                 match_reason=DuplicateMatchReason.PHONE))

    # 3. The application itself
    stage = _first_stage(hiring_round)
    application = Application(
        candidate=candidate, hiring_round=hiring_round, form_version=version,
        current_stage=stage, outcome=ApplicationOutcome.ACTIVE,
        expected_pay=(answers.get(S.EXPECTED_PAY) or "")[:100] or None,
        source_channel_id=_as_int(answers.get(S.SOURCE_CHANNEL)),
        source_post_id=_as_int(answers.get(S.SOURCE_POST)),
        is_repeat_applicant=bool(previous),
        consent_at=now_utc(),
    )
    db.add(application)
    db.flush()

    # 4. Answers and files. If anything fails, remove files already uploaded.
    uploaded: list[str] = []
    try:
        for question in questions:
            if question.id not in clean:
                continue
            value = clean[question.id]
            if question.question_type == QuestionType.FILE_UPLOAD:
                stored = storage.save_upload(db, value, folder=f"applications/round-{hiring_round.id}")
                uploaded.append(stored.path)
                stored.application_id = application.id
                value = {"file_id": stored.id, "filename": stored.original_filename}
            db.add(Answer(application=application, question=question, value=value))

        db.add(StageChange(application=application, to_stage_id=stage.id if stage else None,
                           to_outcome=ApplicationOutcome.ACTIVE, reason="Applied through the public form"))
        record(db, actor=None, action="application.submitted", entity_type="application",
               entity_id=application.id,
               after={"candidate_id": candidate.id, "hiring_round_id": hiring_round.id,
                      "form_version": version.version_number, "repeat": bool(previous)})
        queue_acknowledgement(db, application)
        _notify(db, application, previous, phone_matches)
        db.flush()
    except Exception:
        for path in uploaded:
            try:
                storage.get_store().delete(path)
            except storage.StorageError:
                pass
        raise

    return SubmissionResult(application, bool(previous), phone_matches, uploaded)


def _notify(db, application, previous, phone_matches):
    """Tell the Hiring Director about repeat applicants and possible duplicates."""
    name = application.candidate.full_name
    where = f"{application.hiring_round.job_role.title} · {application.hiring_round.name}"
    link = f"/applications/{application.id}"
    for director in _hiring_directors(db):
        if previous:
            db.add(Notification(user=director, kind="repeat_applicant", link=link,
                                title=f"{name} has applied before",
                                body=f"New application for {where}. Earlier applications: {len(previous)}."))
        if phone_matches:
            db.add(Notification(user=director, kind="possible_duplicate", link=link,
                                title=f"Possible duplicate: {name}",
                                body="Same phone number as another candidate with a different email. Check before merging."))


# ---------- Reading applications (founder pages) ----------

def list_for_round(db: Session, hiring_round: HiringRound, limit: int = 50) -> list[Application]:
    return list(db.scalars(select(Application).where(Application.hiring_round_id == hiring_round.id)
                           .order_by(Application.submitted_at.desc()).limit(limit)))


def count_for_round(db: Session, hiring_round: HiringRound) -> int:
    return db.scalar(select(func.count(Application.id)).where(Application.hiring_round_id == hiring_round.id)) or 0


def duplicate_flags_for(db: Session, candidate: Candidate) -> list[DuplicateFlag]:
    return list(db.scalars(select(DuplicateFlag).where(or_(
        DuplicateFlag.candidate_id == candidate.id, DuplicateFlag.matched_candidate_id == candidate.id))))


def display_answer(question: Question, value) -> dict:
    """How an answer should be shown to founders, using the exact question it answered."""
    if value in (None, "", []):
        return {"text": "—"}
    t = question.question_type
    labels = {o["value"]: o["label"] for o in (question.options or [])}
    if t == QuestionType.FILE_UPLOAD:
        return {"text": value.get("filename", "File"), "file_id": value.get("file_id")}
    if t == QuestionType.CHECKBOXES:
        return {"text": ", ".join(labels.get(v, v) for v in value)}
    if t in (QuestionType.MULTIPLE_CHOICE, QuestionType.DROPDOWN):
        return {"text": labels.get(value, value)}
    if t == QuestionType.LINK:
        return {"text": value, "link": value}
    return {"text": str(value)}

# ---------- The founder note ----------

def set_note(db: Session, application: Application, text: str | None, actor: User) -> None:
    """Save the application's note (blank clears it). Shown on the Candidates list."""
    text = (text or "").strip()[:2000] or None
    if text == application.note:
        return
    before = application.note
    application.note = text
    application.note_updated_at = now_utc() if text else None
    application.note_updated_by_id = actor.id if text else None
    record(db, actor=actor, action="application.note_changed", entity_type="application",
           entity_id=application.id, before={"note": before}, after={"note": text})
    db.flush()