"""Moving applications through a round's workflow, and building the pipeline board."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import Application, HiringRound, Interview, StageChange, TaskAssignment, User, WorkflowStage
from models.enums import ApplicationOutcome, InterviewStatus, TaskStatus
from services import candidates as candidate_service
from services.audit import record
from services.clock import IST, now_utc
from services import applications as application_service


ON_BOARD = (ApplicationOutcome.ACTIVE, ApplicationOutcome.ON_HOLD)


class PipelineError(ValueError):
    """A move that isn't allowed, with a message for the founder."""


def ordered_stages(hiring_round: HiringRound) -> list[WorkflowStage]:
    return sorted(hiring_round.stages, key=lambda s: s.position)


def _outcome_label(outcome: ApplicationOutcome) -> str:
    return outcome.value.replace("_", " ")


# ---------- Moving ----------

def move_to_stage(db: Session, application: Application, stage: WorkflowStage,
                  actor: User, reason: str | None = None, *, save_as_note: bool = True) -> None:
    name = application.candidate.full_name
    if stage.hiring_round_id != application.hiring_round_id:
        raise PipelineError("That stage belongs to a different round.")
    if application.outcome != ApplicationOutcome.ACTIVE:
        raise PipelineError(f"{name} is {_outcome_label(application.outcome)}, so moving is turned off. Reactivate them first.")
    if application.current_stage_id == stage.id:
        raise PipelineError(f"{name} is already in {stage.name}.")

    old = application.current_stage
    reason = (reason or "").strip()[:500] or None
    application.current_stage = stage
    db.add(StageChange(application=application, from_stage_id=old.id if old else None,
                       to_stage_id=stage.id, changed_by_id=actor.id, reason=reason))
    db.flush()
    record(db, actor=actor, action="application.stage_changed", entity_type="application",
           entity_id=application.id, before={"stage": old.name if old else None},
           after={"stage": stage.name}, note=reason)
    if reason and save_as_note:  # a founder's move note becomes the application's note
        application_service.set_note(db, application, reason, actor)


def next_stage(application: Application) -> WorkflowStage | None:
    stages = ordered_stages(application.hiring_round)
    ids = [s.id for s in stages]
    if application.current_stage_id not in ids:
        return stages[0] if stages else None
    i = ids.index(application.current_stage_id)
    return stages[i + 1] if i + 1 < len(stages) else None


# ---------- History ----------

def describe_change(change: StageChange, stage_names: dict[int, str]) -> str:
    """A short sentence for the history timeline."""
    if change.from_stage_id is None and change.from_outcome is None:
        return f"Applied · started in {stage_names.get(change.to_stage_id, 'the first stage')}"
    parts = []
    if change.to_stage_id and change.to_stage_id != change.from_stage_id:
        parts.append(f"{stage_names.get(change.from_stage_id, '—')} → {stage_names.get(change.to_stage_id, 'a removed stage')}")
    if change.to_outcome and change.to_outcome != change.from_outcome:
        parts.append("Reactivated" if change.to_outcome == ApplicationOutcome.ACTIVE
                     else f"Marked {_outcome_label(change.to_outcome)}")
    return " · ".join(parts) or "Updated"


def history_for(application: Application) -> list[dict]:
    names = {s.id: s.name for s in application.hiring_round.stages}
    return [
        {"text": describe_change(c, names), "reason": c.reason, "when": c.created_at,
         "who": c.changed_by.full_name if c.changed_by else "Candidate / system"}
        for c in sorted(application.stage_changes, key=lambda c: c.id, reverse=True)
    ]


# ---------- The board ----------

@dataclass
class Card:
    application: Application
    since: str
    flagged: bool
    prev: WorkflowStage | None = None
    next: WorkflowStage | None = None
    task: tuple[str, str] | None = None  # (label, tone), e.g. ("Task submitted", "ok")
    interview: tuple[str, str] | None = None  # e.g. ("Interview Tue 02 Dec", "info")


@dataclass
class Column:
    stage: WorkflowStage
    cards: list[Card] = field(default_factory=list)


@dataclass
class Board:
    hiring_round: HiringRound
    columns: list[Column]
    closed: dict[str, int]
    total_on_board: int


def since_label(moved_at: datetime, now: datetime) -> str:
    days = (now - moved_at).days
    if days <= 0:
        return "since today"
    return "for 1 day" if days == 1 else f"for {days} days"

def _task_badges(db: Session, applications: list[Application], now: datetime) -> dict[int, tuple[str, str]]:
    """A small label for each application's current task, for the board cards."""
    if not applications:
        return {}
    latest = {}
    for task in db.scalars(select(TaskAssignment).where(
            TaskAssignment.application_id.in_([a.id for a in applications]),
            TaskAssignment.status.in_([TaskStatus.SENT, TaskStatus.SUBMITTED, TaskStatus.NOT_SUBMITTED]))
            .order_by(TaskAssignment.id)):
        latest[task.application_id] = task  # the newest one wins
    badges = {}
    for application_id, task in latest.items():
        if task.status == TaskStatus.SUBMITTED:
            badges[application_id] = ("Task submitted", "ok")
        elif task.status == TaskStatus.NOT_SUBMITTED:
            badges[application_id] = ("Task missed", "bad")
        else:
            hours = (task.current_deadline - now).total_seconds() / 3600
            if hours < 0:
                badges[application_id] = ("Task overdue", "bad")
            elif hours < 24:
                badges[application_id] = (f"Task due in {max(int(hours), 1)}h", "warn")
            else:
                badges[application_id] = (f"Task due in {int(hours // 24)}d", "info")
    return badges

def _interview_badges(db: Session, applications: list[Application], now: datetime) -> dict[int, tuple[str, str]]:
    """A small label for each application's latest interview, for the board cards."""
    if not applications:
        return {}
    latest = {}
    for interview in db.scalars(select(Interview).where(
            Interview.application_id.in_([a.id for a in applications]),
            Interview.status != InterviewStatus.CANCELLED).order_by(Interview.round_number, Interview.id)):
        latest[interview.application_id] = interview  # the latest round wins
    badges = {}
    for application_id, i in latest.items():
        if i.status == InterviewStatus.AWAITING_BOOKING:
            badges[application_id] = ("Picking a slot", "warn")
        elif i.status == InterviewStatus.SCHEDULED:
            badges[application_id] = (("Interview to mark", "warn") if i.scheduled_end < now
                                      else (f"Interview {i.scheduled_start.astimezone(IST):%a %d %b}", "info"))
        elif i.status == InterviewStatus.COMPLETED:
            badges[application_id] = ("Interviewed", "ok")
        elif i.status == InterviewStatus.NO_SHOW:
            badges[application_id] = ("No-show", "bad")
    return badges

def build_board(db: Session, hiring_round: HiringRound) -> Board:
    applications = list(db.scalars(
        select(Application).where(Application.hiring_round_id == hiring_round.id)
        .options(selectinload(Application.candidate)).order_by(Application.submitted_at)))
    on_board = [a for a in applications if a.outcome in ON_BOARD]

    last_moved = {}
    if on_board:
        last_moved = dict(db.execute(
            select(StageChange.application_id, func.max(StageChange.created_at))
            .where(StageChange.application_id.in_([a.id for a in on_board]))
            .group_by(StageChange.application_id)).all())
    flagged = candidate_service.flagged_candidate_ids(db, {a.candidate_id for a in on_board})

    now = now_utc()
    badges = _task_badges(db, on_board, now)
    interview_badges = _interview_badges(db, on_board, now)
    columns = [Column(stage) for stage in ordered_stages(hiring_round)]
    by_stage = {column.stage.id: column for column in columns}
    for application in on_board:
        column = by_stage.get(application.current_stage_id) or (columns[0] if columns else None)
        if column is None:
            continue
        moved_at = last_moved.get(application.id) or application.submitted_at
        card = Card(application, since_label(moved_at, now), application.candidate_id in flagged)
        card.task = badges.get(application.id)
        card.interview = interview_badges.get(application.id)
        column.cards.append(card)

    for i, column in enumerate(columns):
        for card in column.cards:
            card.prev = columns[i - 1].stage if i > 0 else None
            card.next = columns[i + 1].stage if i + 1 < len(columns) else None

    closed = Counter(a.outcome.value for a in applications if a.outcome not in ON_BOARD)
    return Board(hiring_round, columns, dict(closed), len(on_board))



# ---------- The quick review panel ----------

def neighbours(db: Session, application: Application) -> tuple[int | None, int | None, int, int]:
    """(previous id, next id, position, total) within the application's group.
    The group is its board column if it's active/on hold, otherwise the round's same outcome."""
    query = select(Application.id).where(Application.hiring_round_id == application.hiring_round_id)
    if application.outcome in ON_BOARD:
        query = query.where(Application.current_stage_id == application.current_stage_id,
                            Application.outcome.in_(ON_BOARD))
    else:
        query = query.where(Application.outcome == application.outcome)
    ids = list(db.scalars(query.order_by(Application.submitted_at, Application.id)))
    if application.id not in ids:
        return None, None, 0, 0
    i = ids.index(application.id)
    return (ids[i - 1] if i > 0 else None), (ids[i + 1] if i + 1 < len(ids) else None), i + 1, len(ids)