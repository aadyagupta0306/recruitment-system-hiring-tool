"""Application form rules: required questions, draft editing, publishing and versions."""
import copy
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Form, FormVersion, HiringRound, JobRole, Question, User
from models.enums import FormVersionStatus, LookupCategory, QuestionType, SystemField
from services import lookups
from services.audit import record
from services.clock import now_utc
from services.lookups import CATEGORY_INFO
from services.roles import RoleValidationError, _whole_number

CHOICE_TYPES = {QuestionType.MULTIPLE_CHOICE, QuestionType.CHECKBOXES, QuestionType.DROPDOWN}

FILE_TYPE_CHOICES = {"pdf": "PDF", "doc": "Word (.doc, .docx)", "image": "Images (.jpg, .png)"}
FILE_EXTENSIONS = {"pdf": ["pdf"], "doc": ["doc", "docx"], "image": ["jpg", "jpeg", "png"]}
DEFAULT_MAX_MB = 10
MAX_MB_LIMIT = 25

# The questions every form must have (SOP section 4.2), in their starting order
SYSTEM_QUESTIONS = [
    (SystemField.FULL_NAME, QuestionType.SHORT_TEXT, "Full name", None),
    (SystemField.EMAIL, QuestionType.EMAIL, "Email address", "We'll send updates about your application here."),
    (SystemField.PHONE, QuestionType.PHONE, "Phone number", "Include your country code if you're outside India."),
    (SystemField.RESUME, QuestionType.FILE_UPLOAD, "Resume / CV", "PDF, up to 10 MB."),
    (SystemField.PORTFOLIO, QuestionType.LINK, "Portfolio or work samples",
     "A link to your portfolio, Behance, Google Drive folder or Instagram."),
    (SystemField.EXPECTED_PAY, QuestionType.SHORT_TEXT, "Expected pay", "e.g. ₹10,000–15,000 per month"),
    (SystemField.SOURCE_CHANNEL, QuestionType.DROPDOWN, "Where did you find this opportunity?", None),
    (SystemField.SOURCE_POST, QuestionType.DROPDOWN, "Whose hiring post did you see?", None),
]
REQUIRED_SYSTEM_FIELDS = [key for key, *_ in SYSTEM_QUESTIONS if key != SystemField.PORTFOLIO]
SOURCE_LISTS = {
    SystemField.SOURCE_CHANNEL: LookupCategory.SOURCE_CHANNEL,
    SystemField.SOURCE_POST: LookupCategory.SOURCE_POST,
}


class FormError(ValueError):
    """A form change that isn't allowed, with a message for the founder."""


class QuestionValidationError(RoleValidationError):
    """One friendly message per field of the question form."""


# ---------- Question input ----------

@dataclass
class QuestionInput:
    question_type: QuestionType
    label: str
    help_text: str | None
    is_required: bool
    options: list[dict] | None
    settings: dict | None

    @classmethod
    def from_form(cls, values: dict, allowed_types: list[str] | None = None,
                  is_system: bool = False, system_file: bool = False) -> "QuestionInput":
        """Validate the question editor. For required (system) questions only the wording is read,
        plus the file settings for the CV question (system_file=True)."""
        errors: dict[str, str] = {}

        label = (values.get("label") or "").strip()
        if not label:
            errors["label"] = "Write the question."
        elif len(label) > 500:
            errors["label"] = "Keep the question under 500 characters."

        help_text = (values.get("help_text") or "").strip() or None
        if help_text and len(help_text) > 1000:
            errors["help_text"] = "Keep the hint under 1,000 characters."

        question_type, options, settings = QuestionType.SHORT_TEXT, None, None
        if not is_system:
            try:
                question_type = QuestionType(values.get("question_type"))
            except ValueError:
                errors["question_type"] = "Choose a question type."

            if question_type in CHOICE_TYPES:
                choices, seen = [], set()
                for line in (values.get("options_text") or "").splitlines():
                    line = line.strip()
                    if line and line.lower() not in seen:
                        seen.add(line.lower())
                        choices.append(line)
                if len(choices) < 2:
                    errors["options_text"] = "Add at least two choices, one per line."
                elif any(len(choice) > 200 for choice in choices):
                    errors["options_text"] = "Keep each choice under 200 characters."
                options = [{"value": choice, "label": choice} for choice in choices]

        if question_type == QuestionType.FILE_UPLOAD or system_file:
            if system_file:
                question_type = QuestionType.FILE_UPLOAD
            kinds = [kind for kind in (allowed_types or []) if kind in FILE_TYPE_CHOICES]
            if not kinds:
                errors["allowed_types"] = "Choose at least one file type."
            max_mb = _whole_number(values.get("max_size_mb"), "max_size_mb", errors, 1, MAX_MB_LIMIT)
            settings = {"allowed_types": kinds, "max_size_mb": max_mb or DEFAULT_MAX_MB}

        if errors:
            raise QuestionValidationError(errors)

        return cls(question_type=question_type, label=label, help_text=help_text,
                   is_required=bool(values.get("is_required")), options=options, settings=settings)


def question_to_values(question: Question) -> dict:
    """Turn a saved question back into editor values."""
    settings = question.settings or {}
    return {
        "question_type": question.question_type.value,
        "label": question.label,
        "help_text": question.help_text or "",
        "is_required": question.is_required,
        "options_text": "\n".join(o["label"] for o in (question.options or [])),
        "allowed_types": settings.get("allowed_types", ["pdf"]),
        "max_size_mb": str(settings.get("max_size_mb", DEFAULT_MAX_MB)),
    }


# ---------- Looking things up ----------

def get_form(db: Session, hiring_round: HiringRound) -> Form | None:
    return db.scalar(select(Form).where(Form.hiring_round_id == hiring_round.id))


def versions(form: Form) -> list[FormVersion]:
    return sorted(form.versions, key=lambda v: v.version_number)


def draft_version(form: Form) -> FormVersion | None:
    return next((v for v in form.versions if v.status == FormVersionStatus.DRAFT), None)


def published_version(form: Form) -> FormVersion | None:
    return next((v for v in form.versions if v.status == FormVersionStatus.PUBLISHED), None)


def ordered_questions(version: FormVersion) -> list[Question]:
    return sorted(version.questions, key=lambda q: q.position)


# ---------- Audit helpers ----------

def _snapshot(version: FormVersion) -> dict:
    return {
        "version": version.version_number,
        "status": version.status.value,
        "questions": [f"{q.position}. {q.label}" for q in ordered_questions(version)],
    }


def _log(db, actor, action, version, before=None):
    record(db, actor=actor, action=f"form.{action}", entity_type="form",
           entity_id=version.form.id, before=before, after=_snapshot(version))


def _renumber(version: FormVersion) -> None:
    for i, question in enumerate(ordered_questions(version), start=1):
        question.position = i


def _require_draft(version: FormVersion) -> None:
    if version.status != FormVersionStatus.DRAFT:
        raise FormError("Published versions can't be changed. Start a new draft to make edits.")


# ---------- Creating a form ----------

def system_questions(role: JobRole) -> list[Question]:
    questions = []
    for i, (key, question_type, label, help_text) in enumerate(SYSTEM_QUESTIONS, start=1):
        settings = None
        if key == SystemField.RESUME:
            settings = {"allowed_types": ["pdf"], "max_size_mb": DEFAULT_MAX_MB}
        questions.append(Question(
            position=i, question_type=question_type, label=label, help_text=help_text,
            is_required=role.portfolio_required if key == SystemField.PORTFOLIO else True,
            system_key=key, settings=settings,
        ))
    return questions


def create_form(db: Session, hiring_round: HiringRound, actor: User) -> Form:
    if get_form(db, hiring_round) is not None:
        raise FormError("This round already has a form.")
    role = hiring_round.job_role
    form = Form(hiring_round=hiring_round, title=f"{role.title} at BEING.", intro_text=role.description)
    version = FormVersion(form=form, version_number=1, status=FormVersionStatus.DRAFT)
    version.questions = system_questions(role)
    db.add(form)
    db.flush()
    _log(db, actor, "created", version)
    return form


def update_form_details(db: Session, form: Form, title: str, intro_text: str, actor: User) -> None:
    title = (title or "").strip()
    if not title:
        raise FormError("Give the form a title.")
    if len(title) > 200:
        raise FormError("Keep the title under 200 characters.")
    before = {"title": form.title, "intro_text": form.intro_text}
    form.title = title
    form.intro_text = (intro_text or "").strip() or None
    db.flush()
    record(db, actor=actor, action="form.details_updated", entity_type="form", entity_id=form.id,
           before=before, after={"title": form.title, "intro_text": form.intro_text})


# ---------- Editing a draft ----------

def add_question(db: Session, version: FormVersion, data: QuestionInput, actor: User) -> Question:
    _require_draft(version)
    before = _snapshot(version)
    _renumber(version)
    question = Question(
        position=len(version.questions) + 1, question_type=data.question_type, label=data.label,
        help_text=data.help_text, is_required=data.is_required,
        options=data.options, settings=data.settings,
    )
    version.questions.append(question)
    db.flush()
    _log(db, actor, "question_added", version, before)
    return question


def update_question(db: Session, question: Question, data: QuestionInput, actor: User) -> None:
    version = question.form_version
    _require_draft(version)
    before = _snapshot(version)
    question.label = data.label
    question.help_text = data.help_text
    if question.system_key is None:
        question.question_type = data.question_type
        question.is_required = data.is_required
        question.options = data.options
        question.settings = data.settings
    elif question.system_key == SystemField.RESUME and data.settings:
        question.settings = data.settings
    db.flush()
    _log(db, actor, "question_updated", version, before)


def move_question(db: Session, question: Question, direction: str, actor: User) -> None:
    version = question.form_version
    _require_draft(version)
    questions = ordered_questions(version)
    i = questions.index(question)
    j = {"up": i - 1, "down": i + 1}.get(direction)
    if j is None or j < 0 or j >= len(questions):
        raise FormError("That question can't move any further.")
    before = _snapshot(version)
    questions[i].position, questions[j].position = questions[j].position, questions[i].position
    db.flush()
    _log(db, actor, "question_moved", version, before)


def remove_question(db: Session, question: Question, actor: User) -> None:
    version = question.form_version
    _require_draft(version)
    if question.system_key is not None and question.system_key != SystemField.PORTFOLIO:
        raise FormError("This question is required on every application, so it can't be removed. You can reword it.")
    before = _snapshot(version)
    version.questions.remove(question)
    _renumber(version)
    db.flush()
    _log(db, actor, "question_removed", version, before)


def restore_portfolio(db: Session, version: FormVersion, actor: User) -> Question:
    """Add the portfolio question back if it was removed."""
    _require_draft(version)
    if any(q.system_key == SystemField.PORTFOLIO for q in version.questions):
        raise FormError("This form already asks for a portfolio.")
    _, question_type, label, help_text = next(q for q in SYSTEM_QUESTIONS if q[0] == SystemField.PORTFOLIO)
    before = _snapshot(version)
    _renumber(version)
    question = Question(position=len(version.questions) + 1, question_type=question_type, label=label,
                        help_text=help_text, is_required=True, system_key=SystemField.PORTFOLIO)
    version.questions.append(question)
    db.flush()
    _log(db, actor, "question_added", version, before)
    return question


# ---------- Publishing and versions ----------

def publish_problems(db: Session, version: FormVersion) -> list[str]:
    """Everything that would stop this draft from being published."""
    problems = []
    keys = {q.system_key for q in version.questions if q.system_key}
    if any(field not in keys for field in REQUIRED_SYSTEM_FIELDS):
        problems.append("Some required questions are missing.")
    for category in SOURCE_LISTS.values():
        if not lookups.list_options(db, category, active_only=True):
            problems.append(f"The “{CATEGORY_INFO[category]['title']}” list in Settings has no visible options.")
    for question in version.questions:
        if question.system_key is None and question.question_type in CHOICE_TYPES and len(question.options or []) < 2:
            problems.append(f"“{question.label}” needs at least two choices.")
    return problems


def publish(db: Session, version: FormVersion, actor: User) -> FormVersion:
    if not actor.is_hiring_director:
        raise FormError("Only the Hiring Director can publish a form.")
    _require_draft(version)
    problems = publish_problems(db, version)
    if problems:
        raise FormError(" ".join(problems))

    before = _snapshot(version)
    # Freeze today's Settings lists into the source questions
    for question in version.questions:
        if question.system_key in SOURCE_LISTS:
            category = SOURCE_LISTS[question.system_key]
            question.options = [{"value": str(o.id), "label": o.label}
                                for o in lookups.list_options(db, category, active_only=True)]

    form = version.form
    current = published_version(form)
    if current is not None:  # the old version must step aside first (only one can be live)
        current.status = FormVersionStatus.SUPERSEDED
        current.closed_at = now_utc()
        db.flush()

    version.status = FormVersionStatus.PUBLISHED
    version.published_at = now_utc()
    version.published_by_id = actor.id
    db.flush()
    _log(db, actor, "published", version, before)
    return version


def start_new_draft(db: Session, form: Form, actor: User) -> FormVersion:
    """Copy the live (or latest) version into a new editable draft."""
    if draft_version(form) is not None:
        raise FormError("There's already a draft. Edit that one.")
    source = published_version(form) or versions(form)[-1]
    draft = FormVersion(form=form, version_number=versions(form)[-1].version_number + 1,
                        status=FormVersionStatus.DRAFT)
    draft.questions = [
        Question(position=q.position, question_type=q.question_type, label=q.label,
                 help_text=q.help_text, is_required=q.is_required, system_key=q.system_key,
                 options=copy.deepcopy(q.options), settings=copy.deepcopy(q.settings))
        for q in ordered_questions(source)
    ]
    db.add(draft)  # SQLAlchemy 2.0: linking to a saved parent doesn't add it to the session
    db.flush()
    _log(db, actor, "draft_started", draft)
    return draft


def discard_draft(db: Session, version: FormVersion, actor: User) -> None:
    _require_draft(version)
    form = version.form
    if len(form.versions) == 1:
        raise FormError("This is the only version of the form. Edit it instead of discarding it.")
    _log(db, actor, "draft_discarded", version)
    db.delete(version)
    db.flush()
    db.expire(form, ["versions"])



# ---------- For the builder screen ----------

QUESTION_TYPE_CHOICES = [
    ("short_text", "Short answer"), ("long_text", "Paragraph"),
    ("multiple_choice", "Multiple choice (pick one)"), ("checkboxes", "Checkboxes (pick many)"),
    ("dropdown", "Dropdown"), ("link", "Link"), ("file_upload", "File upload"),
    ("date", "Date"), ("number", "Number"), ("email", "Email"), ("phone", "Phone"),
]


def state_label(form: Form) -> str:
    """A one-line summary, e.g. 'Live (v1) · v2 draft in progress'."""
    live, draft, closed = published_version(form), draft_version(form), closed_version(form)
    if live and draft:
        return f"Live (v{live.version_number}) · v{draft.version_number} draft in progress"
    if live:
        return f"Live (v{live.version_number})"
    if closed and draft:
        return f"Closed (v{closed.version_number}) · v{draft.version_number} draft in progress"
    if closed:
        return f"Closed (v{closed.version_number})"
    if draft:
        return "Draft, not published yet"
    return "Not live"



# ---------- Closing and reopening ----------

def closed_version(form: Form) -> FormVersion | None:
    """The most recent closed version, if any."""
    closed = [v for v in form.versions if v.status == FormVersionStatus.CLOSED]
    return max(closed, key=lambda v: v.version_number) if closed else None


def close_form(db: Session, form: Form, actor: User) -> FormVersion:
    """Stop accepting applications right away. The version itself is kept exactly as it was."""
    if not actor.is_hiring_director:
        raise FormError("Only the Hiring Director can close or reopen a form.")
    live = published_version(form)
    if live is None:
        raise FormError("There's no live version to close.")
    before = _snapshot(live)
    live.status = FormVersionStatus.CLOSED
    live.closed_at = now_utc()
    db.flush()
    _log(db, actor, "closed", live, before)
    return live


def reopen_form(db: Session, form: Form, actor: User) -> FormVersion:
    if not actor.is_hiring_director:
        raise FormError("Only the Hiring Director can close or reopen a form.")
    if published_version(form) is not None:
        raise FormError("The form is already live.")
    version = closed_version(form)
    if version is None:
        raise FormError("There's no closed version to reopen.")
    before = _snapshot(version)
    version.status = FormVersionStatus.PUBLISHED
    version.closed_at = None
    db.flush()
    _log(db, actor, "reopened", version, before)
    return version