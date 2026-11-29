"""All trial tasks in one place: what to review, what's due, extension requests and missed deadlines."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from models import Application, HiringRound, Notification, TaskAssignment, TaskExtension, WorkflowStage
from models.enums import ExtensionStatus, StageType, TaskStatus
from services import task_portal as portal
from services import tasks as task_service
from services.audit import record
from services.clock import now_utc
from services.pipeline import ON_BOARD

TABS = [("review", "To review"), ("waiting", "Waiting for work"),
        ("extensions", "Extension requests"), ("missed", "Missed deadline")]


@dataclass
class Row:
    assignment: TaskAssignment
    label: str
    late: bool = False  # shown in red


def _with_people():
    return (
        selectinload(TaskAssignment.application).selectinload(Application.candidate),
        selectinload(TaskAssignment.application).selectinload(Application.hiring_round)
        .selectinload(HiringRound.job_role),
        selectinload(TaskAssignment.extension),
    )


def _title(assignment: TaskAssignment) -> str:
    return (assignment.brief_snapshot or {}).get("title", "Trial task")


# ---------- Missed deadlines ----------

def mark_missed(db: Session, now: datetime | None = None) -> int:
    """Mark tasks past their deadline (plus the grace period) as missed. Runs when the Dashboard or
    Trial tasks page opens, until Phase 7's job runner takes over. Returns how many were marked."""
    now = now or now_utc()
    overdue = list(db.scalars(
        select(TaskAssignment)
        .where(TaskAssignment.status == TaskStatus.SENT,
               TaskAssignment.current_deadline < now - portal.GRACE)
        .options(*_with_people())
        .with_for_update(skip_locked=True)))  # two open tabs can't both mark (and notify) the same task
    for assignment in overdue:
        assignment.status = TaskStatus.NOT_SUBMITTED
        task_service.cancel_pending_jobs(db, assignment)
        application = assignment.application
        if application.outcome in ON_BOARD:
            for person in portal._people_to_tell(db, assignment):
                db.add(Notification(user_id=person.id, kind="task_missed",
                                    title=f"Missed task deadline: {application.candidate.full_name}",
                                    body=f"{_title(assignment)} · {application.hiring_round.job_role.title}",
                                    link=f"/applications/{application.id}#trial-task"))
        record(db, actor=None, action="task.deadline_missed", entity_type="task_assignment",
               entity_id=assignment.id)
    if overdue:
        db.flush()
    return len(overdue)


# ---------- The four lists ----------

def to_review(db: Session, now: datetime | None = None) -> list[Row]:
    """Work handed in, and the person is still in the Task stage (moving them on = reviewed)."""
    now = now or now_utc()
    query = (select(TaskAssignment).join(TaskAssignment.application).join(Application.current_stage)
             .where(TaskAssignment.status == TaskStatus.SUBMITTED, Application.outcome.in_(ON_BOARD),
                    WorkflowStage.stage_type == StageType.TASK)
             .options(*_with_people()).order_by(TaskAssignment.submitted_at))
    rows = []
    for assignment in db.scalars(query):
        waited = now - (assignment.submitted_at or now)
        hours = int(waited.total_seconds() // 3600)
        label = f"Submitted {hours // 24}d {hours % 24}h ago" if hours >= 24 else f"Submitted {hours}h ago"
        rows.append(Row(assignment, label, waited > portal.REVIEW_WITHIN))
    return rows


def waiting(db: Session, now: datetime | None = None) -> list[Row]:
    now = now or now_utc()
    query = (select(TaskAssignment).join(TaskAssignment.application)
             .where(TaskAssignment.status == TaskStatus.SENT, Application.outcome.in_(ON_BOARD))
             .options(*_with_people()).order_by(TaskAssignment.current_deadline))
    rows = []
    for assignment in db.scalars(query):
        label, overdue = task_service.time_left(assignment.current_deadline, now)
        rows.append(Row(assignment, label, overdue))
    return rows


def extension_requests(db: Session, now: datetime | None = None) -> list[Row]:
    query = (select(TaskAssignment).join(TaskAssignment.extension)
             .where(TaskExtension.status == ExtensionStatus.REQUESTED,
                    TaskAssignment.status.in_([TaskStatus.SENT, TaskStatus.NOT_SUBMITTED]))
             .options(*_with_people()).order_by(TaskExtension.id))
    return [Row(a, f"Wants until {task_service.ist_label(a.extension.requested_deadline)}")
            for a in db.scalars(query)]


def missed(db: Session, now: datetime | None = None) -> list[Row]:
    query = (select(TaskAssignment).join(TaskAssignment.application)
             .where(TaskAssignment.status == TaskStatus.NOT_SUBMITTED, Application.outcome.in_(ON_BOARD))
             .options(*_with_people()).order_by(TaskAssignment.current_deadline.desc()))
    return [Row(a, f"Deadline was {task_service.ist_label(a.current_deadline)}", True)
            for a in db.scalars(query)]