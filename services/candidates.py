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
                                Candidate.phone.ilike(like), Application.note.ilike(like)))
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



# ---------- Profiles, duplicates and WhatsApp ----------

import re  # noqa: E402

from models import User  # noqa: E402
from services.audit import record  # noqa: E402
from services.clock import now_utc  # noqa: E402


class CandidateError(ValueError):
    """An action that isn't allowed, with a message for the founder."""


def whatsapp_link(phone: str | None) -> str | None:
    """A wa.me chat link. Numbers without a country code are treated as Indian (+91)."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "91" + digits
    return f"https://wa.me/{digits}" if 11 <= len(digits) <= 15 else None


def flags_for(db: Session, candidate: Candidate) -> list[dict]:
    """Every duplicate flag involving this person, with the other person and who resolved it."""
    flags = db.scalars(select(DuplicateFlag).where(or_(
        DuplicateFlag.candidate_id == candidate.id, DuplicateFlag.matched_candidate_id == candidate.id))
        .order_by(DuplicateFlag.id)).all()
    items = []
    for flag in flags:
        other = flag.matched_candidate if flag.candidate_id == candidate.id else flag.candidate
        resolver = db.get(User, flag.resolved_by_id) if flag.resolved_by_id else None
        items.append({"flag": flag, "other": other, "resolved_by": resolver.full_name if resolver else None})
    return items


def resolve_flag(db: Session, flag: DuplicateFlag, decision: DuplicateStatus, actor: User) -> None:
    if flag.status != DuplicateStatus.OPEN:
        raise CandidateError("This has already been resolved.")
    if decision not in (DuplicateStatus.SAME_PERSON, DuplicateStatus.DIFFERENT_PERSON):
        raise CandidateError("Choose whether they're the same person or different people.")
    flag.status = decision
    flag.resolved_by_id = actor.id
    flag.resolved_at = now_utc()
    db.flush()
    record(db, actor=actor, action="candidate.duplicate_resolved", entity_type="duplicate_flag",
           entity_id=flag.id,
           after={"decision": decision.value, "candidate_id": flag.candidate_id,
                  "matched_candidate_id": flag.matched_candidate_id})


def toggle_whatsapp(db: Session, application: Application, actor: User) -> bool:
    """Flip the 'Coordinated on WhatsApp' record. Changes nothing else and triggers nothing."""
    application.coordinated_on_whatsapp = not application.coordinated_on_whatsapp
    db.flush()
    record(db, actor=actor, action="application.whatsapp_toggled", entity_type="application",
           entity_id=application.id, after={"coordinated_on_whatsapp": application.coordinated_on_whatsapp})
    return application.coordinated_on_whatsapp