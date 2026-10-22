"""Editable dropdown lists: rejection reasons and application sources."""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import LookupOption, User
from models.enums import LookupCategory
from services.audit import record

CATEGORY_INFO = {
    LookupCategory.REJECTION_REASON: {
        "title": "Rejection reasons",
        "help": "Founders pick one of these whenever a candidate is rejected.",
    },
    LookupCategory.SOURCE_CHANNEL: {
        "title": "Where did you find this opportunity?",
        "help": "Asked on every application form. Powers the source report.",
    },
    LookupCategory.SOURCE_POST: {
        "title": "Whose hiring post did you see?",
        "help": "Asked on every application form. Shows which posts bring in applicants.",
    },
}

DEFAULT_OPTIONS = {
    LookupCategory.REJECTION_REASON: [
        "Portfolio quality", "Skill mismatch", "Compensation mismatch", "Task not submitted",
        "Task quality", "Poor interview performance", "No-show", "Position filled", "Other",
    ],
    LookupCategory.SOURCE_CHANNEL: [
        "Instagram", "LinkedIn", "Referral", "College / placement cell", "WhatsApp group",
        "Job platform (Internshala, Naukri, etc.)", "BEING. website", "Other",
    ],
    LookupCategory.SOURCE_POST: [
        "BEING. official account", "Kush's post", "Anushka's post", "Aadya's post",
        "Ishaan's post", "A team member's post", "Referral", "Other",
    ],
}


class OptionError(ValueError):
    """A list change that isn't allowed, with a message for the founder."""


def list_options(db: Session, category: LookupCategory, active_only: bool = False) -> list[LookupOption]:
    query = (select(LookupOption)
             .where(LookupOption.category == category)
             .order_by(LookupOption.position, LookupOption.id))
    if active_only:
        query = query.where(LookupOption.is_active.is_(True))
    return list(db.scalars(query))


def _clean_label(db: Session, category: LookupCategory, label: str, current: LookupOption | None = None) -> str:
    label = (label or "").strip()
    if not label:
        raise OptionError("Type a name for the option.")
    if len(label) > 120:
        raise OptionError("Keep it under 120 characters.")
    clash = db.scalar(select(LookupOption).where(
        LookupOption.category == category, func.lower(LookupOption.label) == label.lower()))
    if clash is not None and clash is not current:
        raise OptionError(f"“{clash.label}” is already in this list.")
    return label


def _snapshot(option: LookupOption) -> dict:
    return {"category": option.category.value, "label": option.label, "is_active": option.is_active}


def _log(db, actor, action, option, before=None):
    record(db, actor=actor, action=f"lookup.{action}", entity_type="lookup_option",
           entity_id=option.id, before=before, after=_snapshot(option))


def add_option(db: Session, category: LookupCategory, label: str, actor: User) -> LookupOption:
    label = _clean_label(db, category, label)
    last = db.scalar(select(func.max(LookupOption.position)).where(LookupOption.category == category)) or 0
    option = LookupOption(category=category, label=label, position=last + 1, is_active=True)
    db.add(option)
    db.flush()
    _log(db, actor, "option_added", option)
    return option


def rename_option(db: Session, option: LookupOption, label: str, actor: User) -> None:
    label = _clean_label(db, option.category, label, current=option)
    before = _snapshot(option)
    option.label = label
    db.flush()
    _log(db, actor, "option_renamed", option, before)


def move_option(db: Session, option: LookupOption, direction: str, actor: User) -> None:
    options = list_options(db, option.category)
    for i, item in enumerate(options, start=1):  # tidy positions first
        item.position = i
    i = options.index(option)
    j = {"up": i - 1, "down": i + 1}.get(direction)
    if j is None or j < 0 or j >= len(options):
        raise OptionError("That option can't move any further.")
    options[i].position, options[j].position = options[j].position, options[i].position
    db.flush()
    _log(db, actor, "option_moved", option)


def toggle_option(db: Session, option: LookupOption, actor: User) -> None:
    """Hide or show an option. Options are never deleted, so history stays correct."""
    before = _snapshot(option)
    option.is_active = not option.is_active
    db.flush()
    _log(db, actor, "option_shown" if option.is_active else "option_hidden", option, before)


def ensure_defaults(db: Session) -> int:
    """Adds any missing default options. Safe to run more than once. Returns how many were added."""
    added = 0
    for category, labels in DEFAULT_OPTIONS.items():
        existing = {o.label.lower() for o in list_options(db, category)}
        position = len(existing)
        for label in labels:
            if label.lower() not in existing:
                position += 1
                db.add(LookupOption(category=category, label=label, position=position, is_active=True))
                added += 1
    db.flush()
    return added