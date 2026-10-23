"""Finding applications: search and filters for the Candidates page."""
from dataclasses import dataclass

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from models import Application, Candidate, DuplicateFlag, HiringRound, JobRole
from models.enums import ApplicationOutcome, DuplicateStatus

PAGE_SIZE = 100

OUTCOME_LABELS = {
    "active": "Active", "on_hold": "On hold", "rejected": "Rejected",
    "withdrawn": "Withdrawn", "talent_pool": "Talent pool", "hired": "Hired",
}
FLAG_LABELS = {"repeat": "Applied before", "duplicate": "Possible duplicate"}


def _as_int(value):
    try:
        return int(value) if value else None
    except (TypeError, ValueError):
        return None


@dataclass
class Filters:
    q: str = ""
    role_id: int | None = None
    round_id: int | None = None
    outcome: str = ""
    flag: str = ""

    @classmethod
    def from_query(cls, params) -> "Filters":
        outcome = params.get("outcome", "")
        flag = params.get("flag", "")
        return cls(
            q=(params.get("q") or "").strip()[:100],
            role_id=_as_int(params.get("role")),
            round_id=_as_int(params.get("round")),
            outcome=outcome if outcome in OUTCOME_LABELS else "",
            flag=flag if flag in FLAG_LABELS else "",
        )

    @property
    def active(self) -> bool:
        return any([self.q, self.role_id, self.round_id, self.outcome, self.flag])


def _has_open_duplicate_flag():
    return exists().where(
        DuplicateFlag.status == DuplicateStatus.OPEN,
        or_(DuplicateFlag.candidate_id == Candidate.id, DuplicateFlag.matched_candidate_id == Candidate.id),
    )


def search(db: Session, filters: Filters) -> tuple[list[Application], int]:
    """Matching applications (newest first, up to PAGE_SIZE) and the total number of matches."""
    query = (
        select(Application)
        .join(Application.candidate)
        .join(Application.hiring_round)
        .options(
            selectinload(Application.candidate),
            selectinload(Application.hiring_round).selectinload(HiringRound.job_role),
            selectinload(Application.current_stage),
        )
        .order_by(Application.submitted_at.desc(), Application.id.desc())
    )
    if filters.q:
        like = f"%{filters.q}%"
        query = query.where(or_(Candidate.full_name.ilike(like), Candidate.email.ilike(like),
                                Candidate.phone.ilike(like)))
    if filters.role_id:
        query = query.where(HiringRound.job_role_id == filters.role_id)
    if filters.round_id:
        query = query.where(Application.hiring_round_id == filters.round_id)
    if filters.outcome:
        query = query.where(Application.outcome == ApplicationOutcome(filters.outcome))
    if filters.flag == "repeat":
        query = query.where(Application.is_repeat_applicant.is_(True))
    if filters.flag == "duplicate":
        query = query.where(_has_open_duplicate_flag())

    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    return list(db.scalars(query.limit(PAGE_SIZE))), total


def flagged_candidate_ids(db: Session, candidate_ids: set[int]) -> set[int]:
    """Which of these candidates have an unresolved possible-duplicate flag."""
    if not candidate_ids:
        return set()
    rows = db.execute(select(DuplicateFlag.candidate_id, DuplicateFlag.matched_candidate_id).where(
        DuplicateFlag.status == DuplicateStatus.OPEN,
        or_(DuplicateFlag.candidate_id.in_(candidate_ids), DuplicateFlag.matched_candidate_id.in_(candidate_ids)),
    )).all()
    return {cid for pair in rows for cid in pair if cid in candidate_ids}


def filter_choices(db: Session) -> dict:
    roles = list(db.scalars(select(JobRole).order_by(JobRole.title)))
    rounds = list(db.scalars(select(HiringRound).options(selectinload(HiringRound.job_role))
                             .order_by(HiringRound.id.desc())))
    return {"roles": roles, "rounds": rounds}