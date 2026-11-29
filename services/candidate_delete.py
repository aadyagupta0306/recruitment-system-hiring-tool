"""Permanently delete a candidate and everything about them (for when someone asks to be removed)."""
import logging
from dataclasses import dataclass, field

from sqlalchemy import Text, and_, cast, delete, null, or_, select, update
from sqlalchemy.orm import Session

from models.candidate import Application, Candidate, DuplicateFlag
from models.communication import EmailMessage, Notification
from models.file import StoredFile
from models.interview import Interview
from models.offer import Contract, Offer
from models.system import AuditLog, ScheduledJob
from models.task import TaskAssignment, TaskExtension, TaskSubmission
from models.user import User
from services import google_calendar, storage
from services.clock import now_utc

logger = logging.getLogger(__name__)
QUIET = {"synchronize_session": False}


class DeleteError(Exception):
    pass


@dataclass
class Deleted:
    applications: int
    file_paths: list[str] = field(default_factory=list)
    calendar_events: list[str] = field(default_factory=list)


def _link_column(model, table: str):
    """The column in `model` that points at `table` (so we don't depend on exact column names)."""
    for column in model.__table__.columns:
        if any(fk.column.table.name == table for fk in column.foreign_keys):
            return column
    raise RuntimeError(f"{model.__name__} has no link to {table}")


def _ids(db: Session, model, table: str, parent_ids: list[int]) -> list[int]:
    if not parent_ids:
        return []
    return list(db.scalars(select(model.id).where(_link_column(model, table).in_(parent_ids))))


def _target_filters(type_column, id_column, targets: dict[str, list[int]]) -> list:
    """Match rows like (target_type='interview', target_id=5); works for 'interview' and 'interviews'."""
    return [and_(type_column.in_([name, name + "s"]), id_column.in_(ids)) for name, ids in targets.items() if ids]


def delete_candidate(db: Session, candidate: Candidate, actor: User, confirm: str) -> Deleted:
    if not actor.is_hiring_director:
        raise DeleteError("Only the Hiring Director can delete a candidate.")
    if confirm.strip() != "DELETE":
        raise DeleteError("Type DELETE in capitals to confirm.")

    # 1. Find everything that belongs to this person
    app_ids = [a.id for a in candidate.applications]
    interview_ids = _ids(db, Interview, "applications", app_ids)
    assignment_ids = _ids(db, TaskAssignment, "applications", app_ids)
    offer_ids = _ids(db, Offer, "applications", app_ids)
    contract_ids = _ids(db, Contract, "offers", offer_ids)
    submission_ids = _ids(db, TaskSubmission, "task_assignments", assignment_ids)
    extension_ids = _ids(db, TaskExtension, "task_assignments", assignment_ids)
    email_ids = _ids(db, EmailMessage, "applications", app_ids)

    file_filters = []
    if app_ids:
        file_filters.append(StoredFile.application_id.in_(app_ids))
    if submission_ids:
        file_filters.append(StoredFile.task_submission_id.in_(submission_ids))
    if offer_ids:
        file_filters.append(StoredFile.id.in_(select(Offer.contract_file_id).where(Offer.id.in_(offer_ids))))
    if contract_ids:
        file_filters.append(StoredFile.id.in_(select(Contract.signed_file_id).where(Contract.id.in_(contract_ids))))
    files = list(db.execute(select(StoredFile.id, StoredFile.path).where(or_(*file_filters)))) if file_filters else []

    upcoming_events = list(db.scalars(select(Interview.calendar_event_id).where(
        Interview.id.in_(interview_ids), Interview.calendar_event_id.is_not(None),
        Interview.scheduled_start > now_utc()))) if interview_ids else []

    targets = {"candidate": [candidate.id], "application": app_ids, "interview": interview_ids,
               "task_assignment": assignment_ids, "task": assignment_ids, "task_submission": submission_ids,
               "task_extension": extension_ids, "offer": offer_ids, "contract": contract_ids,
               "email_message": email_ids, "email": email_ids}
    # Their details, to find them in free text (notifications, history, summaries)
    needles = [s for s in {candidate.email, candidate.full_name, candidate.phone} if s and len(s) >= 5]

    # 2. Notifications about them
    links = []
    for app_id in app_ids:
        base = f"/applications/{app_id}"
        links += [Notification.link.endswith(base), Notification.link.contains(base + "/"),
                  Notification.link.contains(base + "#"), Notification.link.contains(base + "?")]
    text_hits = [column.contains(n) for n in needles for column in (Notification.title, Notification.body)]
    if links or text_hits:
        db.execute(delete(Notification).where(or_(*links, *text_hits)).execution_options(**QUIET))

    # 3. Reminders and other jobs for them
    job_hits = [*_target_filters(ScheduledJob.target_type, ScheduledJob.target_id, targets),
                *[cast(ScheduledJob.payload, Text).contains(n) for n in needles]]
    db.execute(delete(ScheduledJob).where(or_(*job_hits)).execution_options(**QUIET))

    # 4. History log: keep who-did-what-when, wipe the personal details
    audit_hits = [*_target_filters(AuditLog.entity_type, AuditLog.entity_id, targets),
                  *[cast(column, Text).contains(n) for n in needles for column in (AuditLog.before, AuditLog.after)],
                  *[AuditLog.note.contains(n) for n in needles]]
    db.execute(update(AuditLog).where(or_(*audit_hits))
               .values(before=null(), after=null(), note=None).execution_options(**QUIET))

    # 5. Emails to them or mentioning them that aren't tied to an application
    email_hits = [EmailMessage.to_email == candidate.email,
                  *[column.contains(n) for n in needles for column in (EmailMessage.subject, EmailMessage.body)]]
    db.execute(delete(EmailMessage).where(or_(*email_hits)).execution_options(**QUIET))

    # 6. The records themselves, in a safe order
    file_ids = [f.id for f in files]
    if file_ids:  # unlink files first so nothing blocks the delete
        db.execute(update(StoredFile).where(StoredFile.id.in_(file_ids))
                   .values(application_id=None, task_submission_id=None).execution_options(**QUIET))
    db.execute(delete(DuplicateFlag).where(or_(DuplicateFlag.candidate_id == candidate.id,
                                               DuplicateFlag.matched_candidate_id == candidate.id))
               .execution_options(**QUIET))
    if app_ids:  # the database clears answers, history, emails, interviews, tasks, offers and contracts
        db.execute(delete(Application).where(Application.id.in_(app_ids)).execution_options(**QUIET))
    if file_ids:
        db.execute(delete(StoredFile).where(StoredFile.id.in_(file_ids)).execution_options(**QUIET))
    candidate_id = candidate.id
    db.execute(delete(Candidate).where(Candidate.id == candidate_id).execution_options(**QUIET))

    # 7. One line in the history, with no personal details
    db.add(AuditLog(actor_id=actor.id, action="candidate.deleted", entity_type="candidate", entity_id=None,
                    note=f"A candidate and {len(app_ids)} application(s) were permanently deleted."))
    db.flush()
    db.expire_all()
    return Deleted(applications=len(app_ids), file_paths=[f.path for f in files],
                   calendar_events=list(upcoming_events))


def clean_up_outside(db: Session, result: Deleted) -> None:
    """After the delete is saved: remove their files from storage and cancel upcoming calendar invites."""
    store = storage.get_store()
    for path in result.file_paths:
        try:
            store.delete(path)
        except Exception:
            logger.warning("Couldn't delete a file from storage: %s", path)
    if result.calendar_events:
        try:
            calendar = google_calendar.client_for(db)
            for event_id in result.calendar_events:
                calendar.delete_event(event_id)
        except Exception:
            logger.warning("Couldn't cancel %d calendar invite(s)", len(result.calendar_events))