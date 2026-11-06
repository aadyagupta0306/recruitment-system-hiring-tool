from datetime import timedelta

import pytest
from sqlalchemy import select

from models import EmailMessage, Notification
from models.enums import ExtensionStatus, JobStatus, JobType
from services import task_portal as portal
from services import tasks as task_service
from services.clock import now_utc
from services.tasks import TaskError
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_task_portal import sent
from tests.test_tasks import BASE, jobs_for, make_brief

REASON = "Test: university exams this week"


def email_with_key(db, assignment, key):
    return db.scalar(select(EmailMessage).where(EmailMessage.application_id == assignment.application_id,
                                                EmailMessage.template_key == key))


def test_a_candidate_can_ask_once(public_client, db_session):
    founder, assignment = sent(db_session)
    deadline = assignment.current_deadline
    url = f"/task/{assignment.submission_token}/extension"

    response = public_client.post(url, data={"extra_hours": "48", "reason": REASON}, follow_redirects=False)
    assert response.status_code == 303
    db_session.expire_all()
    assert assignment.extension.status == ExtensionStatus.REQUESTED
    assert assignment.extension.requested_deadline == deadline + timedelta(hours=48)
    assert assignment.current_deadline == deadline  # nothing changes until a founder decides
    assert db_session.scalar(select(Notification).where(
        Notification.user_id == founder.id, Notification.kind == "extension_requested")) is not None

    again = public_client.post(url, data={"extra_hours": "24", "reason": REASON})
    assert again.status_code == 400


def test_a_request_needs_a_reason_and_a_valid_choice(db_session):
    _, assignment = sent(db_session)
    with pytest.raises(portal.ExtensionError):
        portal.request_extension(db_session, assignment, extra_hours=48, reason="")
    with pytest.raises(portal.ExtensionError):
        portal.request_extension(db_session, assignment, extra_hours=100, reason=REASON)


def test_no_requests_after_the_deadline(db_session):
    _, assignment = sent(db_session)
    assignment.current_deadline = now_utc() - timedelta(minutes=5)
    db_session.flush()
    with pytest.raises(portal.ExtensionError):
        portal.request_extension(db_session, assignment, extra_hours=24, reason=REASON)


def test_approving_moves_the_deadline_and_reminders(db_session):
    founder, assignment = sent(db_session)
    original = assignment.current_deadline
    extension = portal.request_extension(db_session, assignment, extra_hours=48, reason=REASON)
    task_service.approve_extension(db_session, assignment, founder, base_url=BASE)

    new = original + timedelta(hours=48)
    assert extension.status == ExtensionStatus.APPROVED
    assert assignment.current_deadline == new
    assert assignment.original_deadline == original
    pending = {(j.job_type, j.run_at) for j in jobs_for(db_session, assignment) if j.status == JobStatus.PENDING}
    assert pending == {(JobType.TASK_DEADLINE_PASSED, new), (JobType.TASK_DEADLINE_REMINDER, new - timedelta(hours=6))}
    assert email_with_key(db_session, assignment, "task_extension_approved") is not None


def test_only_the_hiring_director_decides(db_session):
    _, assignment = sent(db_session)
    portal.request_extension(db_session, assignment, extra_hours=24, reason=REASON)
    other = make_user(db_session, email="other.founder@test.being")
    other.is_hiring_director = False
    with pytest.raises(TaskError):
        task_service.approve_extension(db_session, assignment, other, base_url=BASE)


def test_declining_keeps_the_deadline(db_session):
    founder, assignment = sent(db_session)
    original = assignment.current_deadline
    extension = portal.request_extension(db_session, assignment, extra_hours=24, reason=REASON)
    task_service.decline_extension(db_session, assignment, founder, base_url=BASE)
    assert extension.status == ExtensionStatus.DECLINED
    assert assignment.current_deadline == original
    assert email_with_key(db_session, assignment, "task_extension_declined") is not None


def test_deciding_from_the_application_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    brief = make_brief(db_session, founder, hiring_round.job_role)
    assignment = task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    portal.request_extension(db_session, assignment, extra_hours=24, reason=REASON)

    assert "Extension request" in client.get(f"/applications/{application.id}").text
    response = client.post(f"/tasks/{assignment.id}/extension/approve", follow_redirects=False)
    assert response.status_code == 303
    db_session.expire_all()
    assert assignment.extension.status == ExtensionStatus.APPROVED
    assert "extension was approved" in client.get(f"/task/{assignment.submission_token}").text