"""Job role rules: validation, creation and listing."""
from dataclasses import asdict, dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import Application, HiringRound, JobRole, User
from models.enums import EmploymentType, RecordStatus, TaskPolicy
from services.audit import record

COMPENSATION_UNITS = ["per month", "per project", "per hour", "one-time"]


class RoleValidationError(ValueError):
    """Holds one friendly message per form field that has a problem."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


def _text(value):
    value = (value or "").strip()
    return value or None


def _whole_number(value, field, errors, minimum=None, maximum=None):
    value = (str(value) if value is not None else "").strip().replace(",", "")
    if not value:
        return None
    try:
        number = int(value)
    except ValueError:
        errors[field] = "Enter a whole number."
        return None
    if minimum is not None and number < minimum:
        errors[field] = f"Must be at least {minimum}."
    elif maximum is not None and number > maximum:
        errors[field] = f"Must be {maximum} or less."
    return number


@dataclass
class RoleInput:
    """Clean, validated data for creating or editing a role."""
    title: str
    employment_type: EmploymentType
    owner_id: int | None
    description: str | None
    responsibilities: str | None
    required_skills: str | None
    compensation_min: int | None
    compensation_max: int | None
    compensation_unit: str | None
    positions_count: int | None
    default_task_policy: TaskPolicy
    default_interview_rounds: int
    portfolio_required: bool
    internal_notes: str | None

    @classmethod
    def from_form(cls, values: dict) -> "RoleInput":
        errors: dict[str, str] = {}

        title = _text(values.get("title"))
        if not title:
            errors["title"] = "Give the role a title."
        elif len(title) > 150:
            errors["title"] = "Keep the title under 150 characters."

        try:
            employment_type = EmploymentType(values.get("employment_type"))
        except ValueError:
            errors["employment_type"] = "Choose an employment type."
            employment_type = EmploymentType.INTERN

        try:
            task_policy = TaskPolicy(values.get("default_task_policy"))
        except ValueError:
            errors["default_task_policy"] = "Choose a trial-task policy."
            task_policy = TaskPolicy.OPTIONAL

        pay_min = _whole_number(values.get("compensation_min"), "compensation_min", errors, minimum=0)
        pay_max = _whole_number(values.get("compensation_max"), "compensation_max", errors, minimum=0)
        if pay_min is not None and pay_max is not None and pay_min > pay_max:
            errors["compensation_max"] = "Maximum must be at least the minimum."

        unit = _text(values.get("compensation_unit"))
        if unit and unit not in COMPENSATION_UNITS:
            errors["compensation_unit"] = "Choose a valid pay unit."

        positions = _whole_number(values.get("positions_count"), "positions_count", errors, 1, 100)
        rounds = _whole_number(values.get("default_interview_rounds"), "default_interview_rounds", errors, 1, 5)
        owner_id = _whole_number(values.get("owner_id"), "owner_id", errors, minimum=1)

        if errors:
            raise RoleValidationError(errors)

        if rounds is None:  # SOP default: full-time = 2 rounds, others = 1
            rounds = 2 if employment_type == EmploymentType.FULL_TIME else 1

        return cls(
            title=title,
            employment_type=employment_type,
            owner_id=owner_id,
            description=_text(values.get("description")),
            responsibilities=_text(values.get("responsibilities")),
            required_skills=_text(values.get("required_skills")),
            compensation_min=pay_min,
            compensation_max=pay_max,
            compensation_unit=unit,
            positions_count=positions,
            default_task_policy=task_policy,
            default_interview_rounds=rounds,
            portfolio_required=bool(values.get("portfolio_required")),
            internal_notes=_text(values.get("internal_notes")),
        )


def role_snapshot(role: JobRole) -> dict:
    """The key facts about a role, for the audit log."""
    return {
        "title": role.title,
        "employment_type": role.employment_type.value,
        "status": role.status.value,
        "owner_id": role.owner_id,
        "default_task_policy": role.default_task_policy.value,
        "default_interview_rounds": role.default_interview_rounds,
    }


def list_founders(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.full_name)))


def create_role(db: Session, data: RoleInput, actor: User) -> JobRole:
    if data.owner_id is not None and db.get(User, data.owner_id) is None:
        raise RoleValidationError({"owner_id": "Choose a founder."})
    role = JobRole(**asdict(data), status=RecordStatus.DRAFT)
    db.add(role)
    db.flush()  # gives the role its id
    record(db, actor=actor, action="job_role.created", entity_type="job_role",
           entity_id=role.id, after=role_snapshot(role))
    return role


@dataclass
class RoleRow:
    role: JobRole
    open_rounds: int
    applicants: int


def list_roles(db: Session, status: RecordStatus | None = None) -> list[RoleRow]:
    """Roles with their open-round and applicant counts. 'All' hides archived roles."""
    open_rounds = (
        select(func.count(HiringRound.id))
        .where(HiringRound.job_role_id == JobRole.id, HiringRound.status == RecordStatus.OPEN)
        .correlate(JobRole)
        .scalar_subquery()
    )
    applicants = (
        select(func.count(Application.id))
        .join(HiringRound, Application.hiring_round_id == HiringRound.id)
        .where(HiringRound.job_role_id == JobRole.id)
        .correlate(JobRole)
        .scalar_subquery()
    )
    query = (
        select(JobRole, open_rounds, applicants)
        .options(selectinload(JobRole.owner))
        .order_by(JobRole.updated_at.desc(), JobRole.id.desc())
    )
    if status is None:
        query = query.where(JobRole.status != RecordStatus.ARCHIVED)
    else:
        query = query.where(JobRole.status == status)
    return [RoleRow(role, rounds, people) for role, rounds, people in db.execute(query).all()]


def count_by_status(db: Session) -> dict[str, int]:
    rows = db.execute(select(JobRole.status, func.count()).group_by(JobRole.status)).all()
    counts = {status.value: number for status, number in rows}
    counts["all"] = sum(n for key, n in counts.items() if key != RecordStatus.ARCHIVED.value)
    return counts