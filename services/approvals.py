"""Everything waiting for the Hiring Director, in one place."""
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from models import Application, EmailMessage, HiringRound, Offer, TaskBrief
from models.enums import EmailStatus, OfferStatus, TaskBriefStatus
from services import task_board

TABS = [("emails", "Emails"), ("offers", "Offers"), ("briefs", "Task briefs"), ("extensions", "Extension requests")]


def _application_options(path):
    return (selectinload(path).selectinload(Application.candidate),
            selectinload(path).selectinload(Application.hiring_round).selectinload(HiringRound.job_role))


def emails(db: Session) -> list[EmailMessage]:
    return list(db.scalars(select(EmailMessage)
                           .where(EmailMessage.status.in_([EmailStatus.AWAITING_APPROVAL, EmailStatus.DRAFT]))
                           .options(*_application_options(EmailMessage.application))
                           .order_by(EmailMessage.id)))


def offers(db: Session) -> list[Offer]:
    return list(db.scalars(select(Offer).where(Offer.status == OfferStatus.AWAITING_APPROVAL)
                           .options(*_application_options(Offer.application)).order_by(Offer.id)))


def briefs(db: Session) -> list[TaskBrief]:
    return list(db.scalars(select(TaskBrief).where(TaskBrief.status == TaskBriefStatus.PENDING_APPROVAL)
                           .options(selectinload(TaskBrief.job_role)).order_by(TaskBrief.id)))


def extensions(db: Session) -> list:
    return [row.assignment for row in task_board.extension_requests(db)]


LISTS = {"emails": emails, "offers": offers, "briefs": briefs, "extensions": extensions}


def all_lists(db: Session) -> dict[str, list]:
    return {key: build(db) for key, build in LISTS.items()}


def total(db: Session) -> int:
    return sum(len(items) for items in all_lists(db).values())