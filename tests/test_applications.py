from sqlalchemy import select

from models import Application, DuplicateFlag, EmailMessage, Notification, StageChange, StoredFile
from models.enums import EmailStatus, SystemField
from services import applications as application_service
from services import apply as apply_service
from services import forms
from tests.test_apply import form_data, live_round, question, text_answers
from tests.factories import make_user

import pytest

S = SystemField


def submit(db, hiring_round, version, overrides=None):
    clean, errors = apply_service.validate_answers(forms.ordered_questions(version),
                                                   form_data(version, overrides=overrides))
    assert errors == {}
    return application_service.submit_application(db, hiring_round, version, clean)


def test_submitting_saves_everything(db_session, memory_storage):
    hiring_round, version = live_round(db_session)
    application = submit(db_session, hiring_round, version).application

    assert application.candidate.email == "test.candidate@example.com"
    assert application.current_stage.name == "Review"
    assert application.form_version_id == version.id
    assert application.consent_at is not None
    assert len(application.answers) == 8

    resume = next(a for a in application.answers if a.question.system_key == S.RESUME)
    stored = db_session.get(StoredFile, resume.value["file_id"])
    assert stored.application_id == application.id
    assert stored.path in memory_storage.files

    history = db_session.scalars(select(StageChange).where(StageChange.application_id == application.id)).all()
    assert len(history) == 1


def test_acknowledgement_email_is_queued_without_approval(db_session):
    hiring_round, version = live_round(db_session)
    application = submit(db_session, hiring_round, version).application
    email = db_session.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id))

    assert email.status == EmailStatus.APPROVED
    assert email.requires_approval is False
    assert "Test Public Role" in email.subject
    assert email.body.startswith("Hi Test,")


def test_same_person_cannot_apply_twice_to_one_round(db_session):
    hiring_round, version = live_round(db_session)
    submit(db_session, hiring_round, version)
    with pytest.raises(application_service.AlreadyApplied):
        submit(db_session, hiring_round, version)


def test_repeat_applicant_is_flagged_and_director_notified(db_session):
    founder = make_user(db_session)
    round_a, version_a = live_round(db_session, founder=founder)
    round_b, version_b = live_round(db_session, founder=founder)
    submit(db_session, round_a, version_a)
    second = submit(db_session, round_b, version_b).application

    assert second.is_repeat_applicant is True
    assert len(second.candidate.applications) == 2   # one person, two separate applications
    note = db_session.scalar(select(Notification).where(
        Notification.user_id == founder.id, Notification.kind == "repeat_applicant"))
    assert note is not None


def test_same_phone_with_a_different_email_is_flagged_not_merged(db_session):
    hiring_round, version = live_round(db_session)
    first = submit(db_session, hiring_round, version).application
    second = submit(db_session, hiring_round, version,
                    overrides={S.EMAIL: "someone.else@example.com"}).application

    assert first.candidate_id != second.candidate_id
    flag = db_session.scalar(select(DuplicateFlag).where(DuplicateFlag.candidate_id == second.candidate_id))
    assert flag.matched_candidate_id == first.candidate_id


# ---------- Through the public page ----------

def _post(client, hiring_round, version, extra=None):
    data = {**text_answers(version), "consent": "on", **(extra or {})}
    files = {f"q{question(version, S.RESUME).id}": ("cv.pdf", b"%PDF-1.4 test", "application/pdf")}
    return client.post(f"/apply/{hiring_round.public_token}", data=data, files=files)


def _applications(db, hiring_round):
    return db.scalars(select(Application).where(Application.hiring_round_id == hiring_round.id)).all()


def test_public_submission_is_saved(public_client, db_session):
    hiring_round, version = live_round(db_session)
    response = _post(public_client, hiring_round, version)
    assert "Thanks, Test" in response.text
    assert len(_applications(db_session, hiring_round)) == 1


def test_bots_filling_the_hidden_box_are_ignored(public_client, db_session):
    hiring_round, version = live_round(db_session)
    response = _post(public_client, hiring_round, version, extra={"website": "spam.example"})
    assert response.status_code == 200
    assert _applications(db_session, hiring_round) == []


def test_applying_twice_shows_a_friendly_page(public_client, db_session):
    hiring_round, version = live_round(db_session)
    _post(public_client, hiring_round, version)
    response = _post(public_client, hiring_round, version)
    assert "You have already applied" in response.text
    assert len(_applications(db_session, hiring_round)) == 1


def test_founders_see_answers_against_the_exact_questions(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application

    response = client.get(f"/applications/{application.id}")
    assert response.status_code == 200
    assert "Test Candidate" in response.text
    assert "Resume / CV" in response.text
    assert "cv.pdf" in response.text


def test_round_page_lists_its_applications(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    submit(db_session, hiring_round, version)
    response = client.get(f"/rounds/{hiring_round.id}")
    assert "1 total" in response.text
    assert "Test Candidate" in response.text