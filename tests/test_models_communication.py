from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from models import AuditLog, EmailMessage, EmailTemplate, ScheduledJob
from models.enums import EmailStatus, JobStatus, JobType
from tests.factories import make_application, make_user


def make_email(application, key, **kwargs):
    return EmailMessage(
        application=application,
        to_email=application.candidate.email,
        subject="Update on your application",
        body="Hi Test Candidate, ...",
        idempotency_key=key,
        **kwargs,
    )


def test_approval_required_email_cannot_be_sent_without_approver(db_session):
    application = make_application(db_session)
    db_session.add(make_email(
        application, "rejection:application:1",
        status=EmailStatus.SENT, sent_at=datetime.now(timezone.utc),
    ))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_automatic_email_can_be_sent_without_approval(db_session):
    application = make_application(db_session)
    email = make_email(
        application, "ack:application:1",
        requires_approval=False, status=EmailStatus.SENT, sent_at=datetime.now(timezone.utc),
    )
    db_session.add(email)
    db_session.flush()
    assert email.id is not None


def test_same_email_is_never_queued_twice(db_session):
    application = make_application(db_session)
    db_session.add(make_email(application, "ack:application:1", requires_approval=False))
    db_session.flush()

    db_session.add(make_email(application, "ack:application:1", requires_approval=False))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_role_specific_template_can_override_the_default(db_session):
    application = make_application(db_session)
    role = application.hiring_round.job_role
    default = EmailTemplate(
        key="rejection_after_task", name="Rejection after task",
        subject="Your application to BEING.", body="Hi {{candidate_name}}, ...",
    )
    override = EmailTemplate(
        key="rejection_after_task", name="Rejection after task (Graphic Designer)",
        job_role=role, subject="Your application to BEING.", body="Hi {{candidate_name}}, ...",
    )
    db_session.add_all([default, override])
    db_session.flush()

    db_session.add(EmailTemplate(
        key="rejection_after_task", name="Second default", subject="x", body="y",
    ))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_rescheduled_interview_cancels_old_reminder(db_session):
    old_time = datetime.now(timezone.utc) + timedelta(days=2)
    new_time = old_time + timedelta(days=1)

    old = ScheduledJob(
        job_type=JobType.INTERVIEW_REMINDER_24H,
        run_at=old_time - timedelta(hours=24),
        target_type="interview", target_id=1,
        dedupe_key=f"interview_reminder_24h:interview:1:{old_time.isoformat()}",
    )
    db_session.add(old)
    db_session.flush()

    # Interview moved: cancel the old reminder, schedule a new one
    old.status = JobStatus.CANCELLED
    new = ScheduledJob(
        job_type=JobType.INTERVIEW_REMINDER_24H,
        run_at=new_time - timedelta(hours=24),
        target_type="interview", target_id=1,
        dedupe_key=f"interview_reminder_24h:interview:1:{new_time.isoformat()}",
    )
    db_session.add(new)
    db_session.flush()

    pending = db_session.scalars(
        select(ScheduledJob).where(
            ScheduledJob.target_type == "interview",
            ScheduledJob.target_id == 1,
            ScheduledJob.status == JobStatus.PENDING,
        )
    ).all()
    assert pending == [new]


def test_audit_log_records_before_and_after(db_session):
    director = make_user(db_session)
    application = make_application(db_session)
    entry = AuditLog(
        actor=director,
        action="application.outcome_changed",
        entity_type="application",
        entity_id=application.id,
        before={"outcome": "active"},
        after={"outcome": "rejected", "reason": "Portfolio quality"},
    )
    db_session.add(entry)
    db_session.flush()
    db_session.refresh(entry)

    assert entry.created_at is not None
    assert entry.after["reason"] == "Portfolio quality"