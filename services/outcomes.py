"""Decisions on an application: reject, on hold, withdrawn, talent pool, reactivate."""
from sqlalchemy.orm import Session

from models import Application, LookupOption, StageChange, User
from models.enums import ApplicationOutcome as O
from models.enums import LookupCategory
from services.audit import record

ALLOWED_CHANGES = {
    O.ACTIVE: [O.ON_HOLD, O.REJECTED, O.WITHDRAWN, O.TALENT_POOL],
    O.ON_HOLD: [O.ACTIVE, O.REJECTED, O.WITHDRAWN, O.TALENT_POOL],
    O.REJECTED: [O.ACTIVE, O.TALENT_POOL],
    O.WITHDRAWN: [O.ACTIVE],
    O.TALENT_POOL: [O.ACTIVE],
    O.HIRED: [],  # set by accepting an offer (Phase 6), never by hand
}

ACTION_LABELS = {
    O.ACTIVE: "Reactivate", O.ON_HOLD: "Put on hold", O.REJECTED: "Reject",
    O.WITHDRAWN: "Mark as withdrawn", O.TALENT_POOL: "Move to talent pool",
}
ACTION_HINTS = {
    O.ACTIVE: "Back on the board, in the same stage.",
    O.ON_HOLD: "Stays on the board, but can't be moved until reactivated.",
    O.REJECTED: "Leaves the board. The rejection email goes out after approval (Phase 7).",
    O.WITHDRAWN: "The candidate pulled out.",
    O.TALENT_POOL: "Not for this round, but worth keeping in mind for future roles.",
}
DONE_MESSAGES = {
    O.ACTIVE: "{name} is active again.", O.ON_HOLD: "{name} is on hold.",
    O.REJECTED: "{name} has been rejected.", O.WITHDRAWN: "{name} is marked as withdrawn.",
    O.TALENT_POOL: "{name} is in the talent pool.",
}


class OutcomeError(ValueError):
    """A decision that isn't allowed, with a message for the founder."""


def _label(outcome: O) -> str:
    return outcome.value.replace("_", " ")


def available_actions(application: Application) -> list[dict]:
    return [{"value": o.value, "label": ACTION_LABELS[o], "hint": ACTION_HINTS[o]}
            for o in ALLOWED_CHANGES[application.outcome]]


def change_outcome(db: Session, application: Application, new_outcome: O, actor: User,
                   *, reason_id: int | None = None, note: str | None = None) -> None:
    name = application.candidate.full_name
    if new_outcome == O.HIRED:
        raise OutcomeError("Candidates are marked hired when they accept an offer, which is built in Phase 6.")
    if new_outcome not in ALLOWED_CHANGES[application.outcome]:
        raise OutcomeError(f"{name} is {_label(application.outcome)}, so that change isn't available.")

    note = (note or "").strip()[:500] or None
    reason = None
    if new_outcome == O.REJECTED:
        reason = db.get(LookupOption, reason_id) if reason_id else None
        if reason is None or reason.category != LookupCategory.REJECTION_REASON or not reason.is_active:
            raise OutcomeError("Choose a rejection reason.")

    old = application.outcome
    before = {"outcome": old.value,
              "rejection_reason": application.rejection_reason.label if application.rejection_reason else None}

    application.outcome = new_outcome
    application.rejection_reason = reason          # cleared whenever the new outcome isn't "rejected"
    application.rejection_note = note if reason else None

    history_note = (f"{reason.label}: {note}" if note else reason.label) if reason else note
    stage_id = application.current_stage_id
    db.add(StageChange(application=application, from_stage_id=stage_id, to_stage_id=stage_id,
                       from_outcome=old, to_outcome=new_outcome, changed_by_id=actor.id,
                       reason=history_note))
    db.flush()
    record(db, actor=actor, action="application.outcome_changed", entity_type="application",
           entity_id=application.id, before=before,
           after={"outcome": new_outcome.value, "rejection_reason": reason.label if reason else None},
           note=note)