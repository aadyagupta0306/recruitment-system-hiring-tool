import pytest
from sqlalchemy import Text, cast, select

from models.candidate import Application, Candidate
from models.communication import EmailMessage, Notification
from models.enums import ApplicationOutcome
from models.file import StoredFile
from models.system import AuditLog, ScheduledJob
from services import candidate_delete, decision_emails
from services import interviews as interview_service
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_interviews import form, in_ist
from tests.test_tasks import BASE, setup


def gone(db, model, row_id):
    return db.scalar(select(model.id).where(model.id == row_id)) is None


def test_only_the_hiring_director_can_delete(db_session):
    founder, application, _ = setup(db_session)
    founder.is_hiring_director = False
    with pytest.raises(candidate_delete.DeleteError):
        candidate_delete.delete_candidate(db_session, application.candidate, founder, "DELETE")


def test_you_must_type_delete(db_session):
    founder, application, _ = setup(db_session)
    with pytest.raises(candidate_delete.DeleteError):
        candidate_delete.delete_candidate(db_session, application.candidate, founder, "delete")


def test_everything_about_them_is_removed(db_session):
    founder, application, _ = setup(db_session)
    interview_service.schedule(db_session, application, founder, form(founder, mode="fixed", start=in_ist(48)),
                               base_url=BASE)
    decision_emails.queue_decision(db_session, application, ApplicationOutcome.REJECTED, founder)
    file = StoredFile(bucket="test", path=f"test/delete-me-{application.id}.pdf", original_filename="cv.pdf",
                      content_type="application/pdf", size_bytes=10, application_id=application.id)
    db_session.add(file)
    db_session.flush()
    candidate_id, application_id, file_id = application.candidate.id, application.id, file.id
    email, name = application.candidate.email, application.candidate.full_name
    interview_ids = [i.id for i in db_session.scalars(
        select(interview_service.Interview).where(interview_service.Interview.application_id == application_id))]

    result = candidate_delete.delete_candidate(db_session, application.candidate, founder, "DELETE")

    assert gone(db_session, Candidate, candidate_id)
    assert gone(db_session, Application, application_id)
    assert gone(db_session, StoredFile, file_id)
    assert f"test/delete-me-{application_id}.pdf" in result.file_paths
    assert db_session.scalar(select(EmailMessage.id).where(EmailMessage.to_email == email)) is None
    assert db_session.scalar(select(Notification.id).where(Notification.body.contains(name))) is None
    assert db_session.scalar(select(ScheduledJob.id).where(ScheduledJob.target_id.in_(interview_ids),
                                                           ScheduledJob.target_type.contains("interview"))) is None
    assert db_session.scalar(select(AuditLog.id).where(cast(AuditLog.after, Text).contains(email))) is None
    assert db_session.scalar(select(AuditLog.id).where(AuditLog.action == "candidate.deleted")) is not None


def test_deleting_from_the_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    candidate_id = application.candidate.id

    page = client.get(f"/applications/{application.id}")
    assert "Delete this candidate" in page.text

    wrong = client.post(f"/applications/{application.id}/delete-candidate", data={"confirm": "yes"},
                        follow_redirects=False)
    assert wrong.headers["location"] == f"/applications/{application.id}"
    assert not gone(db_session, Candidate, candidate_id)

    right = client.post(f"/applications/{application.id}/delete-candidate", data={"confirm": "DELETE"},
                        follow_redirects=False)
    assert right.headers["location"] == "/candidates"
    assert gone(db_session, Candidate, candidate_id)