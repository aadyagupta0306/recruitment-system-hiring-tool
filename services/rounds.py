"""Hiring round rules: validation, the starting workflow and status changes."""
from dataclasses import dataclass
from datetime import date, datetime, time

from sqlalchemy.orm import Session

from models import HiringRound, JobRole, User, WorkflowStage
from models.enums import RecordStatus, StageType, TaskPolicy
from services.audit import record
from services.clock import IST, now_utc
from services.roles import ALLOWED_MOVES, RoleActionError, RoleValidationError, _text, _whole_number


class RoundValidationError(RoleValidationError):
    """One friendly message per form field."""


class RoundActionError(RoleActionError):
    """An action that isn't allowed right now."""


def _date(value, field, errors):
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        errors[field] = "Enter a valid date."
        return None


def start_of_day_ist(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=IST)


def end_of_day_ist(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=IST)


@dataclass
class RoundInput:
    name: str
    opens_on: date | None
    closes_on: date | None
    response_days: int
    task_policy: TaskPolicy | None       # None = same as the role
    interview_rounds: int | None         # None = same as the role

    @classmethod
    def from_form(cls, values: dict) -> "RoundInput":
        errors: dict[str, str] = {}

        name = _text(values.get("name"))
        if not name:
            errors["name"] = "Give the round a name, e.g. GD Interns – Nov 2026."
        elif len(name) > 150:
            errors["name"] = "Keep the name under 150 characters."

        opens_on = _date(values.get("opens_on"), "opens_on", errors)
        closes_on = _date(values.get("closes_on"), "closes_on", errors)
        if opens_on and closes_on and closes_on < opens_on:
            errors["closes_on"] = "The closing date must be on or after the opening date."

        response_days = _whole_number(values.get("response_days"), "response_days", errors, 1, 30)

        task_policy = None
        raw_policy = (values.get("task_policy") or "").strip()
        if raw_policy and raw_policy != "inherit":
            try:
                task_policy = TaskPolicy(raw_policy)
            except ValueError:
                errors["task_policy"] = "Choose a trial-task policy."

        interview_rounds = None
        raw_rounds = (values.get("interview_rounds") or "").strip()
        if raw_rounds and raw_rounds != "inherit":
            interview_rounds = _whole_number(raw_rounds, "interview_rounds", errors, 1, 5)

        if errors:
            raise RoundValidationError(errors)

        return cls(
            name=name,
            opens_on=opens_on,
            closes_on=closes_on,
            response_days=response_days or 5,
            task_policy=task_policy,
            interview_rounds=interview_rounds,
        )


def effective_task_policy(hiring_round: HiringRound) -> TaskPolicy:
    return hiring_round.task_policy or hiring_round.job_role.default_task_policy


def effective_interview_rounds(hiring_round: HiringRound) -> int:
    return hiring_round.interview_rounds or hiring_round.job_role.default_interview_rounds


def default_stages(task_policy: TaskPolicy, interview_rounds: int) -> list[WorkflowStage]:
    """The starting pipeline. Founders can change it afterwards."""
    stages = [("Review", StageType.REVIEW), ("Shortlisted", StageType.SHORTLIST)]
    if task_policy != TaskPolicy.NOT_APPLICABLE:
        stages.append(("Trial task", StageType.TASK))
    for n in range(1, interview_rounds + 1):
        label = f"Interview round {n}" if interview_rounds > 1 else "Interview"
        stages.append((label, StageType.INTERVIEW))
    stages.append(("Decision", StageType.DECISION))
    return [
        WorkflowStage(name=name, position=i, stage_type=stage_type)
        for i, (name, stage_type) in enumerate(stages, start=1)
    ]


def round_snapshot(hiring_round: HiringRound) -> dict:
    """Key facts about a round, for the audit log."""
    return {
        "name": hiring_round.name,
        "status": hiring_round.status.value,
        "opens_at": hiring_round.opens_at.isoformat() if hiring_round.opens_at else None,
        "closes_at": hiring_round.closes_at.isoformat() if hiring_round.closes_at else None,
        "response_days": hiring_round.response_days,
        "task_policy": hiring_round.task_policy.value if hiring_round.task_policy else None,
        "interview_rounds": hiring_round.interview_rounds,
        "stages": [stage.name for stage in hiring_round.stages],
    }


def create_round(db: Session, role: JobRole, data: RoundInput, actor: User) -> HiringRound:
    if role.status == RecordStatus.ARCHIVED:
        raise RoundActionError("Restore this role before adding a hiring round.")

    hiring_round = HiringRound(
        job_role=role,
        name=data.name,
        status=RecordStatus.DRAFT,
        opens_at=start_of_day_ist(data.opens_on) if data.opens_on else None,
        closes_at=end_of_day_ist(data.closes_on) if data.closes_on else None,
        response_days=data.response_days,
        task_policy=data.task_policy,
        interview_rounds=data.interview_rounds,
    )
    hiring_round.stages = default_stages(
        data.task_policy or role.default_task_policy,
        data.interview_rounds or role.default_interview_rounds,
    )
    db.add(hiring_round)
    db.flush()
    record(db, actor=actor, action="hiring_round.created", entity_type="hiring_round",
           entity_id=hiring_round.id, after=round_snapshot(hiring_round))
    return hiring_round


# ---------- Status changes ----------

DONE_MESSAGES = {
    RecordStatus.OPEN: "Round is open.",
    RecordStatus.PAUSED: "Round paused. Nothing has been deleted.",
    RecordStatus.CLOSED: "Round closed. You can reopen it any time.",
    RecordStatus.ARCHIVED: "Round archived. Its applications are kept.",
    RecordStatus.DRAFT: "Round restored to draft.",
}


def available_actions(hiring_round: HiringRound) -> list[dict]:
    reopening = hiring_round.status in (RecordStatus.PAUSED, RecordStatus.CLOSED)
    labels = {
        RecordStatus.OPEN: "Reopen round" if reopening else "Open round",
        RecordStatus.PAUSED: "Pause",
        RecordStatus.CLOSED: "Close",
        RecordStatus.ARCHIVED: "Archive",
        RecordStatus.DRAFT: "Restore to draft",
    }
    order = [RecordStatus.OPEN, RecordStatus.PAUSED, RecordStatus.CLOSED,
             RecordStatus.DRAFT, RecordStatus.ARCHIVED]
    allowed = ALLOWED_MOVES[hiring_round.status]
    return [
        {"status": s.value, "label": labels[s], "primary": s == RecordStatus.OPEN}
        for s in order if s in allowed
    ]


def change_status(db: Session, hiring_round: HiringRound, new_status: RecordStatus,
                  actor: User) -> HiringRound:
    if not actor.is_hiring_director:
        raise RoundActionError("Only the Hiring Director can open, pause, close or archive hiring rounds.")
    if new_status not in ALLOWED_MOVES[hiring_round.status]:
        raise RoundActionError(f"A {hiring_round.status.value} round can't be moved to {new_status.value}.")
    if new_status == RecordStatus.OPEN:
        if hiring_round.job_role.status != RecordStatus.OPEN:
            raise RoundActionError("Open the job role first, then its rounds.")
        if hiring_round.closes_at and hiring_round.closes_at <= now_utc():
            raise RoundActionError("The closing date has already passed. Change it before opening the round.")
        from services import forms as form_service  # imported here to keep module loading simple
        form = form_service.get_form(db, hiring_round)
        if form is None or form_service.published_version(form) is None:
            raise RoundActionError("Publish the application form before opening the round.")

    before = round_snapshot(hiring_round)
    hiring_round.status = new_status
    db.flush()
    record(db, actor=actor, action="hiring_round.status_changed", entity_type="hiring_round",
           entity_id=hiring_round.id, before=before, after=round_snapshot(hiring_round))
    return hiring_round



# ---------- Editing ----------

def round_to_values(hiring_round: HiringRound) -> dict:
    """Turn a saved round back into form values for the edit page."""
    def day(value):
        return value.astimezone(IST).date().isoformat() if value else ""

    return {
        "name": hiring_round.name,
        "opens_on": day(hiring_round.opens_at),
        "closes_on": day(hiring_round.closes_at),
        "response_days": str(hiring_round.response_days),
        "task_policy": hiring_round.task_policy.value if hiring_round.task_policy else "inherit",
        "interview_rounds": str(hiring_round.interview_rounds) if hiring_round.interview_rounds else "inherit",
    }


def update_round(db: Session, hiring_round: HiringRound, data: RoundInput, actor: User) -> HiringRound:
    if hiring_round.status == RecordStatus.ARCHIVED:
        raise RoundActionError("Restore this round to draft before editing it.")
    before = round_snapshot(hiring_round)
    hiring_round.name = data.name
    hiring_round.opens_at = start_of_day_ist(data.opens_on) if data.opens_on else None
    hiring_round.closes_at = end_of_day_ist(data.closes_on) if data.closes_on else None
    hiring_round.response_days = data.response_days
    hiring_round.task_policy = data.task_policy
    hiring_round.interview_rounds = data.interview_rounds
    db.flush()
    record(db, actor=actor, action="hiring_round.updated", entity_type="hiring_round",
           entity_id=hiring_round.id, before=before, after=round_snapshot(hiring_round))
    return hiring_round



# ---------- Duplicating ----------

def duplicate_round(db: Session, source: HiringRound, actor: User) -> HiringRound:
    """A draft copy of a round's setup and workflow. Dates and applicants are not copied."""
    role = source.job_role
    if role.status == RecordStatus.ARCHIVED:
        raise RoundActionError("Restore this role before adding a hiring round.")

    copy = HiringRound(
        job_role=role,
        name=f"{source.name[:143]} (copy)",
        status=RecordStatus.DRAFT,
        response_days=source.response_days,
        task_policy=source.task_policy,
        interview_rounds=source.interview_rounds,
    )
    copy.stages = [
        WorkflowStage(name=s.name, stage_type=s.stage_type, position=s.position)
        for s in sorted(source.stages, key=lambda s: s.position)
    ]
    db.add(copy)
    db.flush()
    record(db, actor=actor, action="hiring_round.duplicated", entity_type="hiring_round",
           entity_id=copy.id, after=round_snapshot(copy), note=f"Copied from round #{source.id}")
    return copy



# ---------- Closing automatically ----------

def auto_close_if_past_deadline(db: Session, hiring_round: HiringRound, now=None) -> bool:
    """Close an open round whose closing date has passed. Returns True if it closed it."""
    now = now or now_utc()
    if (hiring_round.status != RecordStatus.OPEN or hiring_round.closes_at is None
            or hiring_round.closes_at > now):
        return False
    before = round_snapshot(hiring_round)
    hiring_round.status = RecordStatus.CLOSED
    db.flush()
    record(db, actor=None, action="hiring_round.auto_closed", entity_type="hiring_round",
           entity_id=hiring_round.id, before=before, after=round_snapshot(hiring_round),
           note="Closing date passed")
    return True