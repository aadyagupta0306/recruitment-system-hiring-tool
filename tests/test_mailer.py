import base64
from tests.test_applications import submit
from tests.test_apply import live_round

import pytest
from sqlalchemy import select

from models import EmailMessage, Notification
from models.enums import EmailStatus
from services import google_calendar as google
from services import mailer
from services.mailer import MailError
from tests.factories import make_user
from tests.test_tasks import setup


class FakeGoogle:
    """Stands in for Gmail in tests."""

    def __init__(self):
        self.sent = []
        self.fail = False

    def send_raw(self, raw):
        if self.fail:
            raise google.CalendarError("Test: Gmail is down")
        self.sent.append(raw)
        return f"test-message-{len(self.sent)}"


@pytest.fixture
def fake_google():
    fake = FakeGoogle()
    google.set_override(fake)
    return fake


def queued_email(db):
    """Applying queues the 'application received' email."""
    founder, application, _ = setup(db)
    email = db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                 EmailMessage.template_key == "application_received"))
    return founder, email


def test_nothing_is_sent_while_sending_is_off(db_session, fake_google):
    founder, email = queued_email(db_session)
    mailer.turn_off(db_session, founder)
    result = mailer.send_due(db_session)
    assert result.stopped
    assert email.status == EmailStatus.APPROVED
    assert fake_google.sent == []


def test_turning_on_can_skip_old_emails(db_session, fake_google):
    founder, email = queued_email(db_session)
    skipped = mailer.turn_on(db_session, founder, skip_old=True)
    assert skipped >= 1
    assert email.status == EmailStatus.CANCELLED
    assert mailer.sending_enabled(db_session)


def test_queued_emails_are_sent(db_session, fake_google):
    founder, email = queued_email(db_session)
    mailer.turn_on(db_session, founder, skip_old=False)
    mailer.send_due(db_session, limit=100000)
    assert email.status == EmailStatus.SENT
    assert email.sent_at is not None
    assert email.provider_message_id.startswith("test-message-")


def test_failures_are_retried_then_marked_failed(db_session, fake_google):
    founder, email = queued_email(db_session)
    fake_google.fail = True
    for _ in range(mailer.MAX_ATTEMPTS):
        assert mailer.send_one(db_session, email, fake_google) is False
    assert email.status == EmailStatus.FAILED
    assert db_session.scalar(select(Notification).where(Notification.user_id == founder.id,
                                                        Notification.kind == "email_failed")) is not None
    mailer.retry(db_session, email, founder)
    assert email.status == EmailStatus.APPROVED
    assert email.attempt_count == 0


def test_only_the_director_switches_sending(db_session):
    other = make_user(db_session, email="other.founder@test.being")
    other.is_hiring_director = False
    with pytest.raises(MailError):
        mailer.turn_on(db_session, other, skip_old=True)


def test_the_built_email(db_session):
    raw = mailer.build_raw(to="test@example.com", subject="Test\nsubject", body="Hello", from_address="info@test.being")
    text = base64.urlsafe_b64decode(raw).decode()
    assert "To: test@example.com" in text
    assert "Subject: Test subject" in text
    assert "BEING." in text


def test_the_email_pages(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    email = db_session.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                         EmailMessage.template_key == "application_received"))
    for key, _ in mailer.TABS:
        assert client.get(f"/emails?tab={key}").status_code == 200
    page = client.get(f"/emails/{email.id}")
    assert page.status_code == 200
    assert email.to_email in page.text