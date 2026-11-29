import pytest
from sqlalchemy import select

from models import EmailMessage
from models.enums import EmailStatus
from services import email_catalog as catalog
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round

ACK = catalog.KIND_BY_KEY["application_received"]


def acknowledgement(db, application):
    return db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                EmailMessage.template_key == "application_received"))


def test_every_standard_email_fills_in_with_sample_details():
    for kind in catalog.KINDS:
        subject, body = catalog.preview(kind, kind.subject, kind.body)
        assert "{{" not in subject + body, kind.key


def test_custom_wording_is_used_for_new_emails(db_session):
    founder = make_user(db_session)
    hiring_round, version = live_round(db_session, founder=founder)
    catalog.save(db_session, ACK, founder, role_id=None, subject="Test: thanks, {{candidate_name}}",
                 body="Test body for {{role_title}}", needs_approval=False)
    application = submit(db_session, hiring_round, version).application
    email = acknowledgement(db_session, application)
    assert email.subject == "Test: thanks, Test"
    assert email.status == EmailStatus.APPROVED


def test_a_role_version_wins_for_that_role(db_session):
    founder = make_user(db_session)
    hiring_round, version = live_round(db_session, founder=founder)
    catalog.save(db_session, ACK, founder, role_id=None, subject="Test: all roles", body="Test body", needs_approval=False)
    catalog.save(db_session, ACK, founder, role_id=hiring_round.job_role_id, subject="Test: this role only",
                 body="Test body", needs_approval=False)
    application = submit(db_session, hiring_round, version).application
    assert acknowledgement(db_session, application).subject == "Test: this role only"


def test_needs_approval_holds_the_email(db_session):
    founder = make_user(db_session)
    hiring_round, version = live_round(db_session, founder=founder)
    catalog.save(db_session, ACK, founder, role_id=None, subject="Test subject", body="Test body", needs_approval=True)
    application = submit(db_session, hiring_round, version).application
    email = acknowledgement(db_session, application)
    assert email.status == EmailStatus.AWAITING_APPROVAL
    assert email.requires_approval is True


def test_unknown_placeholders_are_refused(db_session):
    founder = make_user(db_session)
    with pytest.raises(catalog.TemplateSaveError) as caught:
        catalog.save(db_session, ACK, founder, role_id=None, subject="Hi {{candidate_name}}",
                     body="Your task: {{task_link}}", needs_approval=False)
    assert "placeholders" in caught.value.errors


def test_only_the_director_can_save(db_session):
    other = make_user(db_session, email="other.founder@test.being")
    other.is_hiring_director = False
    with pytest.raises(catalog.TemplateSaveError):
        catalog.save(db_session, ACK, other, role_id=None, subject="Test", body="Test", needs_approval=False)


def test_reset_goes_back_to_the_standard_wording(db_session):
    founder = make_user(db_session)
    catalog.save(db_session, ACK, founder, role_id=None, subject="Test: custom", body="Test body", needs_approval=False)
    catalog.reset(db_session, ACK, founder, role_id=None)
    assert catalog.current(db_session, ACK, None)["source"] == "standard"


def test_the_template_pages(signed_in_client):
    client, _ = signed_in_client
    assert client.get("/settings/emails").status_code == 200
    assert client.get("/settings/emails/application_received").status_code == 200
    preview = client.post("/settings/emails/application_received/preview",
                          data={"subject": "Hi {{candidate_name}}", "body": "Thanks for applying for {{role_title}}"})
    assert "Hi Aadya" in preview.text
    assert "Graphic Designer" in preview.text
    response = client.post("/settings/emails/application_received", follow_redirects=False,
                           data={"subject": "Test: hi {{candidate_name}}", "body": "Test body", "needs_approval": ""})
    assert response.status_code == 303

def test_plain_words_become_details():
    text, not_allowed = catalog.from_friendly(ACK, "Hi [First name], thanks for applying for [role]. [Task link] (see [this])")
    assert "{{candidate_name}}" in text
    assert "{{role_title}}" in text
    assert "(see [this])" in text  # normal brackets stay as they are
    assert not_allowed == ["Task link"]  # not part of this email
    assert catalog.to_friendly("Hi {{candidate_name}}") == "Hi [First name]"