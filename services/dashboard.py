"""The numbers and lists on the dashboard."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import Application, DuplicateFlag, EmailMessage, HiringRound, WorkflowStage
from models.enums import ApplicationOutcome, DuplicateStatus, EmailStatus, RecordStatus, StageType
from services.clock import IST, now_utc
from services.pipeline import ON_BOARD
from services import interview_board, task_board


def working_days_since(moment: datetime, now: datetime) -> int:
    """Weekdays (Mon–Fri) that have passed since `moment`, counted on India dates."""
    day = moment.astimezone(IST).date()
    end = now.astimezone(IST).date()
    count = 0
    while day < end:
        day += timedelta(days=1)
        if day.weekday() < 5:
            count += 1
    return count


@dataclass
class Waiting:
    application: Application
    days: int
    overdue: bool


@dataclass
class RoundSummary:
    hiring_round: HiringRound
    total: int
    stage_counts: list[tuple[str, int]]


@dataclass
class Dashboard:
    new_this_week: int
    awaiting_review: int
    overdue: int
    duplicates: int
    emails_queued: int
    waiting: list[Waiting]
    rounds: list[RoundSummary]
    closing_soon: list[HiringRound]
    duplicate_flags: list[DuplicateFlag]
    recent: list[Application]
    tasks_to_review: int
    extension_requests: int
    interviews_this_week: int
    offers_waiting: int
    contracts_to_finish: int


def build(db: Session, now: datetime | None = None) -> Dashboard:
    now = now or now_utc()
    with_round = selectinload(Application.hiring_round).selectinload(HiringRound.job_role)

    # Waiting for a reply: active applications in a review-type stage, oldest first
    in_review = db.scalars(
        select(Application).join(Application.current_stage)
        .where(Application.outcome == ApplicationOutcome.ACTIVE, WorkflowStage.stage_type == StageType.REVIEW)
        .options(selectinload(Application.candidate), with_round)
        .order_by(Application.submitted_at)).all()
    waiting = []
    for application in in_review:
        days = working_days_since(application.submitted_at, now)
        waiting.append(Waiting(application, days, days > application.hiring_round.response_days))

    # Open rounds with a mini funnel
    open_rounds = list(db.scalars(
        select(HiringRound).where(HiringRound.status == RecordStatus.OPEN)
        .options(selectinload(HiringRound.job_role), selectinload(HiringRound.stages))
        .order_by(HiringRound.closes_at.asc().nulls_last(), HiringRound.id)))
    ids = [r.id for r in open_rounds]
    per_stage, totals = {}, {}
    if ids:
        for round_id, stage_id, count in db.execute(
                select(Application.hiring_round_id, Application.current_stage_id, func.count())
                .where(Application.hiring_round_id.in_(ids), Application.outcome.in_(ON_BOARD))
                .group_by(Application.hiring_round_id, Application.current_stage_id)):
            per_stage[(round_id, stage_id)] = count
        totals = dict(db.execute(
            select(Application.hiring_round_id, func.count())
            .where(Application.hiring_round_id.in_(ids)).group_by(Application.hiring_round_id)).all())
    rounds = [
        RoundSummary(r, totals.get(r.id, 0),
                     [(s.name, per_stage.get((r.id, s.id), 0)) for s in sorted(r.stages, key=lambda s: s.position)])
        for r in open_rounds
    ]

    open_flag = DuplicateFlag.status == DuplicateStatus.OPEN
    return Dashboard(
        new_this_week=db.scalar(select(func.count(Application.id))
                                .where(Application.submitted_at >= now - timedelta(days=7))) or 0,
        awaiting_review=len(waiting),
        overdue=sum(1 for w in waiting if w.overdue),
        duplicates=db.scalar(select(func.count(DuplicateFlag.id)).where(open_flag)) or 0,
        emails_queued=db.scalar(select(func.count(EmailMessage.id))
                                .where(EmailMessage.status == EmailStatus.APPROVED)) or 0,
        waiting=waiting[:8],
        rounds=rounds,
        closing_soon=[r for r in open_rounds if r.closes_at and now <= r.closes_at <= now + timedelta(days=3)],
        duplicate_flags=list(db.scalars(select(DuplicateFlag).where(open_flag)
                                        .order_by(DuplicateFlag.id.desc()).limit(5))),
        recent=list(db.scalars(select(Application).options(selectinload(Application.candidate), with_round)
                               .order_by(Application.submitted_at.desc()).limit(6))),
        tasks_to_review=len(task_board.to_review(db, now)),
        extension_requests=len(task_board.extension_requests(db, now)),
        interviews_this_week=interview_board.count_this_week(db, now),
        offers_waiting=interview_board.count_offers_waiting(db),
        contracts_to_finish=len(interview_board.contracts(db, now=now)),
    )