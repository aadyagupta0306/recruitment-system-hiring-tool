from datetime import timedelta

import pytest
from sqlalchemy import select

from models import EmailMessage, Notification, StoredFile
from models.enums import JobStatus, JobType, TaskStatus
from services import briefs
from services import task_portal as portal
from services import tasks as task_service
from services.clock import now_utc
from tests.test_briefs import PDF_BYTES, pdf_upload
from tests.test_tasks import BASE, jobs_for, setup

WORK = "https://drive.google.com/test-work"


def sent(db):
    founder, application, brief = setup(db)
    return founder, task_service.send_task(db, application, brief, founder, base_url=BASE)


def test_the_task_page_opens_with_its_private_link(public_client, db_session):
    _, assignment = sent(db_session)
    page = public_client.get(f"/task/{assignment.submission_token}")
    assert page.status_code == 200
    assert "Test task brief" in page.text
    assert "Three test posts" in page.text
    assert public_client.get("/task/not-a-real-token").status_code == 404


def test_handing_in_a_link(public_client, db_session):
    founder, assignment = sent(db_session)
    url = f"/task/{assignment.submission_token}"
    response = public_client.post(url, data={"links": WORK, "note": "Test note"}, follow_redirects=False)
    assert response.status_code == 303

    db_session.expire_all()
    assert assignment.status == TaskStatus.SUBMITTED
    assert assignment.submissions[-1].links == [WORK]
    assert db_session.scalar(select(Notification).where(
        Notification.user_id == founder.id, Notification.kind == "task_submitted")) is not None
    assert db_session.scalar(select(EmailMessage).where(
        EmailMessage.application_id == assignment.application_id,
        EmailMessage.template_key == "task_received")) is not None
    jobs = jobs_for(db_session, assignment)
    assert all(j.status == JobStatus.CANCELLED for j in jobs if j.job_type != JobType.TASK_REVIEW_OVERDUE)
    assert any(j.job_type == JobType.TASK_REVIEW_OVERDUE and j.status == JobStatus.PENDING for j in jobs)
    assert "received" in public_client.get(url).text


def test_handing_in_a_file(public_client, db_session):
    _, assignment = sent(db_session)
    response = public_client.post(f"/task/{assignment.submission_token}", data={"links": ""},
                                  files=[("files", ("work.pdf", b"%PDF-1.4 test work", "application/pdf"))],
                                  follow_redirects=False)
    assert response.status_code == 303
    db_session.expire_all()
    submission = assignment.submissions[-1]
    stored = db_session.scalars(select(StoredFile).where(StoredFile.task_submission_id == submission.id)).all()
    assert [f.original_filename for f in stored] == ["work.pdf"]


def test_empty_and_fake_submissions_are_refused(public_client, db_session):
    _, assignment = sent(db_session)
    url = f"/task/{assignment.submission_token}"
    empty = public_client.post(url, data={"links": "", "note": ""})
    assert empty.status_code == 400
    assert "Upload at least one file" in empty.text
    fake = public_client.post(url, data={"links": ""},
                              files=[("files", ("work.pdf", b"not a pdf", "application/pdf"))])
    assert fake.status_code == 400
    assert "does not look like" in fake.text
    assert assignment.status == TaskStatus.SENT


def test_after_the_deadline_the_page_closes(public_client, db_session):
    _, assignment = sent(db_session)
    assignment.current_deadline = now_utc() - timedelta(hours=1)
    db_session.flush()
    url = f"/task/{assignment.submission_token}"
    assert "The deadline for this task has passed" in public_client.get(url).text
    assert public_client.post(url, data={"links": WORK}).status_code == 409


def test_work_just_after_the_deadline_is_accepted_as_late(db_session):
    _, assignment = sent(db_session)
    assignment.current_deadline = now_utc() - timedelta(minutes=5)
    db_session.flush()
    portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")
    assert assignment.status == TaskStatus.SUBMITTED
    assert assignment.is_late is True


def test_work_can_only_be_handed_in_once(db_session):
    _, assignment = sent(db_session)
    portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")
    with pytest.raises(portal.SubmissionClosed):
        portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")


def test_a_cancelled_task_is_no_longer_active(public_client, db_session):
    founder, assignment = sent(db_session)
    task_service.cancel_task(db_session, assignment, founder, "Sent the wrong brief")
    assert "no longer active" in public_client.get(f"/task/{assignment.submission_token}").text


def test_the_brief_pdf_is_served_only_for_pdf_briefs(public_client, db_session):
    founder, application, written = setup(db_session)
    first = task_service.send_task(db_session, application, written, founder, base_url=BASE)
    assert public_client.get(f"/task/{first.submission_token}/brief").status_code == 404
    task_service.cancel_task(db_session, first, founder, "Switching to the PDF brief")

    values = {"job_role_id": str(application.hiring_round.job_role.id), "title": "Test PDF task",
              "mode": "pdf", "deliverables": "Test work", "deadline_hours": "48"}
    pdf_brief = briefs.create_brief(db_session, briefs.BriefInput.from_form(values), founder, pdf=pdf_upload())
    briefs.approve(db_session, pdf_brief, founder)
    second = task_service.send_task(db_session, application, pdf_brief, founder, base_url=BASE)
    response = public_client.get(f"/task/{second.submission_token}/brief")
    assert response.status_code == 200
    assert response.content == PDF_BYTES