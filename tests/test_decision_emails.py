from sqlalchemy import select

from models import EmailMessage
from models.enums import ApplicationOutcome, EmailStatus
from services import decision_emails, mailer
from services import interviews as interview_service
from services import offers as offer_service
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_interviews import form, in_ist
from tests.test_offers import approved_offer, ready
from tests.test_tasks import BASE, setup


def email_of(db, application, key):
    return db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                EmailMessage.template_key == key))


def test_a_rejection_email_waits_for_approval(db_session):
    founder, application, _ = setup(db_session)
    email = decision_emails.queue_decision(db_session, application, ApplicationOutcome.REJECTED, founder)
    assert email.status == EmailStatus.AWAITING_APPROVAL
    assert email.template_key == "rejection"
    assert application.candidate.full_name.split()[0] in email.body


def test_a_talent_pool_email(db_session):
    founder, application, _ = setup(db_session)
    email = decision_emails.queue_decision(db_session, application, ApplicationOutcome.TALENT_POOL, founder)
    assert email.template_key == "talent_pool"
    assert email.status == EmailStatus.AWAITING_APPROVAL


def test_other_decisions_send_nothing(db_session):
    founder, application, _ = setup(db_session)
    assert decision_emails.queue_decision(db_session, application, ApplicationOutcome.ON_HOLD, founder) is None


def test_deciding_on_the_page_with_an_email(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    response = client.post(f"/applications/{application.id}/outcome", follow_redirects=False,
                           data={"outcome": "talent_pool", "note": "", "send_email": "on"})
    assert response.status_code == 303
    assert email_of(db_session, application, "talent_pool") is not None


def test_info_is_told_when_an_interview_is_set(db_session):
    founder, application, _ = setup(db_session)
    interview_service.schedule(db_session, application, founder, form(founder, mode="fixed", start=in_ist(48)),
                               base_url=BASE)
    alert = email_of(db_session, application, "alert_interview")
    assert alert.to_email == mailer._from_address(db_session)
    assert alert.subject.startswith("Interview set:")


def test_info_is_told_when_someone_is_hired(db_session):
    founder, application = ready(db_session)
    offer = approved_offer(db_session, founder, application)
    offer_service.send(db_session, offer, founder)
    offer_service.respond(db_session, offer, founder, accepted=True)
    assert email_of(db_session, application, "alert_hired") is not None