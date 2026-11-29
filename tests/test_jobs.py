from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from models import EmailMessage, Notification, ScheduledJob
from models.enums import JobStatus, JobType, TaskStatus
from services import app_settings, jobs
from services import interviews as interview_service
from services import task_portal as portal
from services.clock import IST, now_utc
from tests.test_interviews import form, in_ist
from tests.test_task_portal import WORK, sent
from tests.test_tasks import BASE, setup


def job_of(db, target_type, target_id, job_type):
    return db.scalar(select(ScheduledJob).where(ScheduledJob.target_type == target_type,
                                                ScheduledJob.target_id == target_id,
                                                ScheduledJob.job_type == job_type,
                                                ScheduledJob.status == JobStatus.PENDING))


def make_due(db, *jobs_to_run):
    for job in jobs_to_run:
        job.run_at = now_utc() - timedelta(minutes=1)
    db.flush()


def emails(db, application_id, key):
    return db.scalars(select(EmailMessage).where(EmailMessage.application_id == application_id,
                                                 EmailMessage.template_key == key)).all()


def notified(db, user, kind):
    return db.scalar(select(Notification).where(Notification.user_id == user.id, Notification.kind == kind)) is not None


def test_task_reminder_is_emailed(db_session):
    _, assignment = sent(db_session)
    job = job_of(db_session, "task_assignment", assignment.id, JobType.TASK_DEADLINE_REMINDER)
    make_due(db_session, job)
    jobs.run_once(db_session)
    assert job.status == JobStatus.DONE
    reminder = emails(db_session, assignment.application_id, "task_reminder")
    assert len(reminder) == 1
    assert f"/task/{assignment.submission_token}" in reminder[0].body


def test_no_reminder_once_submitted(db_session):
    _, assignment = sent(db_session)
    job = job_of(db_session, "task_assignment", assignment.id, JobType.TASK_DEADLINE_REMINDER)
    assignment.status = TaskStatus.SUBMITTED
    assignment.submitted_at = now_utc()
    make_due(db_session, job)
    jobs.run_once(db_session)
    assert job.status == JobStatus.DONE
    assert emails(db_session, assignment.application_id, "task_reminder") == []


def test_review_overdue_nudges_the_founders(db_session):
    founder, assignment = sent(db_session)
    portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")
    job = job_of(db_session, "task_assignment", assignment.id, JobType.TASK_REVIEW_OVERDUE)
    make_due(db_session, job)
    jobs.run_once(db_session)
    assert notified(db_session, founder, "task_review_overdue")


def test_interview_reminders(db_session):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(db_session, application, founder,
                                           form(founder, mode="fixed", start=in_ist(48)), base_url=BASE)
    make_due(db_session, job_of(db_session, "interview", interview.id, JobType.INTERVIEW_REMINDER_24H),
             job_of(db_session, "interview", interview.id, JobType.INTERVIEW_REMINDER_1H))
    jobs.run_once(db_session)
    assert len(emails(db_session, application.id, "interview_reminder")) == 2
    assert notified(db_session, founder, "interview_soon")


def test_a_failing_job_is_retried_then_failed(db_session, monkeypatch):
    _, assignment = sent(db_session)
    job = job_of(db_session, "task_assignment", assignment.id, JobType.TASK_DEADLINE_REMINDER)

    def broken(db, job, now):
        raise RuntimeError("Test: broken handler")

    monkeypatch.setitem(jobs.HANDLERS, JobType.TASK_DEADLINE_REMINDER, broken)
    make_due(db_session, job)
    jobs.run_once(db_session)
    assert job.status == JobStatus.PENDING
    assert job.attempts == 1
    assert job.run_at > now_utc()
    for _ in range(jobs.MAX_ATTEMPTS - 1):
        make_due(db_session, job)
        jobs.run_once(db_session)
    assert job.status == JobStatus.FAILED


def test_daily_summary_once_a_day(db_session):
    today_ist = datetime.now(IST)
    at_eight = today_ist.replace(hour=8, minute=0, second=0, microsecond=0)
    at_ten = today_ist.replace(hour=10, minute=0, second=0, microsecond=0)
    app_settings.put(db_session, jobs.SUMMARY_KEY, None)

    assert jobs.maybe_daily_summary(db_session, at_eight) is False
    jobs.maybe_daily_summary(db_session, at_ten)
    jobs.maybe_daily_summary(db_session, at_ten)
    key = f"daily_summary:{at_ten.date().isoformat()}"
    assert len(db_session.scalars(select(EmailMessage).where(EmailMessage.idempotency_key == key)).all()) == 1


def test_a_run_leaves_a_heartbeat(db_session):
    jobs.run_once(db_session)
    assert app_settings.get(db_session, jobs.RUNNER_KEY)["last_run"]


def test_run_jobs_button(signed_in_client):
    client, _ = signed_in_client
    assert client.post("/emails/run-jobs", follow_redirects=False).status_code == 303