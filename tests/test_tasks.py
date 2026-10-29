from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from models import EmailMessage, ScheduledJob
from models.enums import (ApplicationOutcome, EmailStatus, JobStatus, JobType, StageType,
                          TaskPolicy, TaskStatus)
from services import briefs
from services import tasks as task_service
from services.clock import now_utc
from services.tasks import TaskError
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round

BASE = "https://rms.test"


def make_brief(db, founder, role, approve=True):
    values = {"job_role_id": str(role.id), "title": "Test task brief", "mode": "written",
              "context": "Make three test posts.", "deliverables": "Three test posts", "deadline_hours": "48"}
    brief = briefs.create_brief(db, briefs.BriefInput.from_form(values), founder)
    if approve:
        briefs.approve(db, brief, founder)
    return brief


def setup(db):
    founder = make_user(db)
    hiring_round, version = live_round(db, founder=founder)
    application = submit(db, hiring_round, version).application
    return founder, application, make_brief(db, founder, hiring_round.job_role)


def jobs_for(db, assignment):
    return list(db.scalars(select(ScheduledJob).where(ScheduledJob.target_type == "task_assignment",
                                                      ScheduledJob.target_id == assignment.id)))


def invitation(db, application):
    return db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                EmailMessage.template_key == "task_invitation"))


def test_sending_a_task(db_session):
    founder, application, brief = setup(db_session)
    before = now_utc()
    assignment = task_service.send_task(db_session, application, brief, founder, base_url=BASE)

    assert assignment.status == TaskStatus.SENT
    assert 47.9 < (assignment.current_deadline - before).total_seconds() / 3600 < 48.1
    assert application.current_stage.stage_type == StageType.TASK
    assert f"{BASE}/task/{assignment.submission_token}" in invitation(db_session, application).body
    assert {j.job_type for j in jobs_for(db_session, assignment)} == {
        JobType.TASK_DEADLINE_REMINDER, JobType.TASK_DEADLINE_PASSED}


def test_the_candidate_keeps_the_brief_they_were_sent(db_session):
    founder, application, brief = setup(db_session)
    assignment = task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    brief.title = "Test brief changed later"
    db_session.flush()
    assert assignment.brief_snapshot["title"] == "Test task brief"


def test_only_one_open_task_and_only_approved_briefs(db_session):
    founder, application, brief = setup(db_session)
    draft = make_brief(db_session, founder, application.hiring_round.job_role, approve=False)
    with pytest.raises(TaskError):
        task_service.send_task(db_session, application, draft, founder, base_url=BASE)
    task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    with pytest.raises(TaskError):
        task_service.send_task(db_session, application, brief, founder, base_url=BASE)


def test_inactive_applicants_and_rounds_without_tasks(db_session):
    founder, application, brief = setup(db_session)
    application.outcome = ApplicationOutcome.ON_HOLD
    with pytest.raises(TaskError):
        task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    application.outcome = ApplicationOutcome.ACTIVE
    application.hiring_round.task_policy = TaskPolicy.NOT_APPLICABLE
    with pytest.raises(TaskError):
        task_service.send_task(db_session, application, brief, founder, base_url=BASE)


def test_custom_deadline_is_read_as_india_time(db_session):
    assert task_service.parse_deadline("2026-11-02T18:00") == datetime(2026, 11, 2, 12, 30, tzinfo=timezone.utc)
    founder, application, brief = setup(db_session)
    with pytest.raises(TaskError):
        task_service.send_task(db_session, application, brief, founder, base_url=BASE,
                               deadline=now_utc() - timedelta(hours=1))


def test_skipping_needs_a_reason_and_respects_the_policy(db_session):
    founder, application, brief = setup(db_session)
    with pytest.raises(TaskError):
        task_service.skip_task(db_session, application, founder, "")

    other = make_user(db_session, email="other.founder@test.being")
    other.is_hiring_director = False
    application.hiring_round.task_policy = TaskPolicy.REQUIRED
    with pytest.raises(TaskError):
        task_service.skip_task(db_session, application, other, "Portfolio already shows this")

    skipped = task_service.skip_task(db_session, application, founder, "Portfolio already shows this")
    assert skipped.status == TaskStatus.SKIPPED


def test_cancelling_stops_reminders_and_the_email(db_session):
    founder, application, brief = setup(db_session)
    assignment = task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    task_service.cancel_task(db_session, assignment, founder, "Sent the wrong brief")

    assert assignment.status == TaskStatus.CANCELLED
    assert all(j.status == JobStatus.CANCELLED for j in jobs_for(db_session, assignment))
    assert invitation(db_session, application).status == EmailStatus.CANCELLED
    again = task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    assert again.status == TaskStatus.SENT


def test_sending_from_the_application_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    brief = make_brief(db_session, founder, hiring_round.job_role)

    response = client.post(f"/applications/{application.id}/task/send",
                           data={"brief_id": str(brief.id), "deadline": ""}, follow_redirects=False)
    assert response.status_code == 303
    page = client.get(f"/applications/{application.id}").text
    assert "Test task brief" in page
    assert "/task/" in page