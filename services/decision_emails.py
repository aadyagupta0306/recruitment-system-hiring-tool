"""Emails that go with a decision (rejection, talent pool). By default they wait for the Hiring Director."""
from datetime import datetime

from sqlalchemy.orm import Session

from models import Application, EmailMessage, User
from models.enums import ApplicationOutcome
from services import outbox
from services.clock import now_utc

REJECTION_KEY = "rejection"
REJECTION_SUBJECT = "Your application for {{role_title}} at BEING."
REJECTION_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Thank you for applying for the {{role_title}} role at BEING., and for the time you gave it.\n\n"
    "We've decided not to take your application forward this time. We know that's not what you hoped to hear.\n\n"
    "We'd be happy to see you apply again in future. All the best!\n\n"
    "Team BEING."
)
TALENT_POOL_KEY = "talent_pool"
TALENT_POOL_SUBJECT = "About your application at BEING."
TALENT_POOL_BODY = (
    "Hi {{candidate_name}},\n\n"
    "Thank you for applying for the {{role_title}} role at BEING.\n\n"
    "We don't have the right spot for you in this round, but we really liked what we saw. "
    "We'd like to keep your details and reach out when something fits.\n\n"
    "Talk soon,\n"
    "Team BEING."
)

EMAILS = {
    ApplicationOutcome.REJECTED: (REJECTION_KEY, REJECTION_SUBJECT, REJECTION_BODY),
    ApplicationOutcome.TALENT_POOL: (TALENT_POOL_KEY, TALENT_POOL_SUBJECT, TALENT_POOL_BODY),
}


def queue_decision(db: Session, application: Application, outcome: ApplicationOutcome, actor: User,
                   now: datetime | None = None) -> EmailMessage | None:
    """Queue the email for this decision (if it has one). It waits in Approvals unless its template says otherwise."""
    if outcome not in EMAILS:
        return None
    key, subject, body = EMAILS[outcome]
    now = now or now_utc()
    values = {"candidate_name": application.candidate.full_name.split()[0],
              "role_title": application.hiring_round.job_role.title, "company_name": "BEING."}
    return outbox.queue(db, application=application, key=key, subject=subject, body=body, values=values,
                        actor=actor, needs_approval=True,
                        idempotency_key=f"{key}:application:{application.id}:{now:%Y%m%d%H%M%S%f}")