"""Editing a hiring round's workflow stages: add, rename, move, remove."""
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from models import Application, HiringRound, StageChange, User, WorkflowStage
from models.enums import RecordStatus, StageType
from services.audit import record

STAGE_TYPE_CHOICES = [
    ("review", "Review"), ("shortlist", "Shortlist"), ("task", "Trial task"),
    ("interview", "Interview"), ("decision", "Decision"), ("custom", "Custom"),
]


class WorkflowError(ValueError):
    """A workflow change that isn't allowed, with a message for the founder."""


def ordered_stages(hiring_round: HiringRound) -> list[WorkflowStage]:
    return sorted(hiring_round.stages, key=lambda s: s.position)


def _summary(hiring_round: HiringRound) -> list[str]:
    return [f"{s.name} ({s.stage_type.value})" for s in ordered_stages(hiring_round)]


def _renumber(hiring_round: HiringRound) -> None:
    for i, stage in enumerate(ordered_stages(hiring_round), start=1):
        stage.position = i


def _check_editable(hiring_round: HiringRound) -> None:
    if hiring_round.status == RecordStatus.ARCHIVED:
        raise WorkflowError("This round is archived. Restore it to draft to change its workflow.")


def _clean_name(hiring_round: HiringRound, name: str, current: WorkflowStage | None = None) -> str:
    name = (name or "").strip()
    if not name:
        raise WorkflowError("Give the stage a name.")
    if len(name) > 100:
        raise WorkflowError("Keep the stage name under 100 characters.")
    for stage in hiring_round.stages:
        if stage is not current and stage.name.lower() == name.lower():
            raise WorkflowError(f"There's already a stage called “{stage.name}”.")
    return name


def _parse_type(value: str) -> StageType:
    try:
        return StageType(value)
    except ValueError:
        raise WorkflowError("Choose a stage type.") from None


def _log(db, hiring_round, actor, action, before):
    record(db, actor=actor, action=f"workflow.{action}", entity_type="hiring_round",
           entity_id=hiring_round.id, before={"stages": before},
           after={"stages": _summary(hiring_round)})


def add_stage(db: Session, hiring_round: HiringRound, name: str, stage_type: str, actor: User) -> WorkflowStage:
    """Adds a stage just before 'Decision' (or at the end if there's no Decision stage last)."""
    _check_editable(hiring_round)
    name = _clean_name(hiring_round, name)
    parsed_type = _parse_type(stage_type)
    before = _summary(hiring_round)

    stages = ordered_stages(hiring_round)
    if stages and stages[-1].stage_type == StageType.DECISION:
        position = stages[-1].position
        stages[-1].position += 1
    else:
        position = len(stages) + 1

    stage = WorkflowStage(name=name, stage_type=parsed_type, position=position)
    hiring_round.stages.append(stage)
    _renumber(hiring_round)
    db.flush()
    _log(db, hiring_round, actor, "stage_added", before)
    return stage


def update_stage(db: Session, stage: WorkflowStage, name: str, stage_type: str, actor: User) -> WorkflowStage:
    hiring_round = stage.hiring_round
    _check_editable(hiring_round)
    name = _clean_name(hiring_round, name, current=stage)
    parsed_type = _parse_type(stage_type)
    before = _summary(hiring_round)
    stage.name = name
    stage.stage_type = parsed_type
    db.flush()
    _log(db, hiring_round, actor, "stage_updated", before)
    return stage


def move_stage(db: Session, stage: WorkflowStage, direction: str, actor: User) -> None:
    hiring_round = stage.hiring_round
    _check_editable(hiring_round)
    stages = ordered_stages(hiring_round)
    i = stages.index(stage)
    j = {"up": i - 1, "down": i + 1}.get(direction)
    if j is None or j < 0 or j >= len(stages):
        raise WorkflowError("That stage can't move any further.")
    before = _summary(hiring_round)
    stages[i].position, stages[j].position = stages[j].position, stages[i].position
    db.flush()
    _log(db, hiring_round, actor, "stage_moved", before)


def stage_in_use(db: Session, stage: WorkflowStage) -> bool:
    """True if any application is in this stage now, or has ever moved through it."""
    in_pipeline = db.scalar(select(exists().where(Application.current_stage_id == stage.id)))
    in_history = db.scalar(select(exists().where(
        or_(StageChange.from_stage_id == stage.id, StageChange.to_stage_id == stage.id))))
    return bool(in_pipeline or in_history)


def remove_stage(db: Session, stage: WorkflowStage, actor: User) -> None:
    hiring_round = stage.hiring_round
    _check_editable(hiring_round)
    if len(hiring_round.stages) <= 1:
        raise WorkflowError("A round needs at least one stage.")
    if stage_in_use(db, stage):
        raise WorkflowError(
            f"“{stage.name}” has applications in it or in its history, so it can't be removed. Rename it instead.")
    before = _summary(hiring_round)
    hiring_round.stages.remove(stage)
    _renumber(hiring_round)
    db.flush()
    _log(db, hiring_round, actor, "stage_removed", before)