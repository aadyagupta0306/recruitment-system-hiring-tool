from datetime import timedelta

import pytest
from sqlalchemy import select

from models import EmailMessage, Notification, StageChange
from models.enums import ApplicationOutcome, EmailStatus, OfferStatus, StageType
from services import interviews as interview_service
from services import offers as offer_service
from services.clock import IST, now_utc
from services.offers import OfferError, OfferInput, OfferValidationError
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_interview_feedback import as_if_it_happened
from tests.test_interviews import form, in_ist
from tests.test_tasks import BASE, setup

PAY = "Test ₹15,000 per month"


def interviewed(db, founder, application):
    interview = interview_service.schedule(db, application, founder, form(founder, mode="fixed", start=in_ist(48)),
                                           base_url=BASE)
    as_if_it_happened(db, interview)
    interview_service.mark_outcome(db, interview, founder, "completed")


def ready(db):
    founder, application, _ = setup(db)
    interviewed(db, founder, application)
    return founder, application


def next_week():
    return (now_utc().astimezone(IST).date() + timedelta(days=7)).isoformat()


def terms(**overrides):
    values = {"compensation": PAY, "start_date": next_week(), "response_deadline": in_ist(72),
              "terms": "Test: 3-month remote internship."}
    values.update(overrides)
    return OfferInput.from_form(values)


def other_founder(db):
    other = make_user(db, email="other.founder@test.being")
    other.is_hiring_director = False
    db.flush()
    return other


def approved_offer(db, founder, application):
    offer = offer_service.select_candidate(db, application, founder)
    offer_service.save_terms(db, offer, founder, terms())
    offer_service.approve(db, offer, founder)
    return offer


def offer_email(db, application):
    return db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                EmailMessage.template_key == "offer_letter"))


def test_selecting_without_an_interview_needs_a_note(db_session):
    founder, application, _ = setup(db_session)
    with pytest.raises(OfferError):
        offer_service.select_candidate(db_session, application, founder)
    offer = offer_service.select_candidate(db_session, application, founder, "Test: spoke on call, strong reels")
    assert offer.status == OfferStatus.PREPARING
    assert application.note == "Selected: Test: spoke on call, strong reels"


def test_only_the_director_or_role_owner_selects(db_session):
    founder, application = ready(db_session)
    other = other_founder(db_session)
    with pytest.raises(OfferError):
        offer_service.select_candidate(db_session, application, other)
    application.hiring_round.job_role.owner_id = other.id
    db_session.flush()
    offer = offer_service.select_candidate(db_session, application, other)
    assert offer.status == OfferStatus.PREPARING
    assert offer.selection_approved_by_id == other.id


def test_selecting_moves_to_the_decision_stage_once(db_session):
    founder, application = ready(db_session)
    offer_service.select_candidate(db_session, application, founder)
    assert application.current_stage.stage_type == StageType.DECISION
    with pytest.raises(OfferError):
        offer_service.select_candidate(db_session, application, founder)


def test_the_offer_needs_the_directors_approval(db_session):
    founder, application = ready(db_session)
    other = other_founder(db_session)
    application.hiring_round.job_role.owner_id = other.id
    offer = offer_service.select_candidate(db_session, application, other)

    with pytest.raises(OfferError):  # details not filled in yet
        offer_service.submit(db_session, offer, other)
    offer_service.save_terms(db_session, offer, other, terms())
    offer_service.submit(db_session, offer, other)
    assert offer.status == OfferStatus.AWAITING_APPROVAL
    assert db_session.scalar(select(Notification).where(Notification.user_id == founder.id,
                                                        Notification.kind == "offer_approval")) is not None
    with pytest.raises(OfferError):
        offer_service.approve(db_session, offer, other)
    offer_service.approve(db_session, offer, founder)
    assert offer.status == OfferStatus.APPROVED
    assert offer.offer_approved_by_id == founder.id


def test_bad_offer_details_are_refused(db_session):
    founder, application = ready(db_session)
    offer = offer_service.select_candidate(db_session, application, founder)
    with pytest.raises(OfferValidationError) as caught:
        offer_service.save_terms(db_session, offer, founder, terms(compensation="", start_date="2020-01-01"))
    assert {"compensation", "start_date"} <= set(caught.value.errors)


def test_sending_and_accepting_makes_them_hired(db_session):
    founder, application = ready(db_session)
    offer = approved_offer(db_session, founder, application)
    offer_service.send(db_session, offer, founder)
    email = offer_email(db_session, application)
    assert PAY in email.body
    assert email.approved_by_id == founder.id
    assert offer.status == OfferStatus.SENT

    offer_service.respond(db_session, offer, founder, accepted=True)
    assert offer.status == OfferStatus.ACCEPTED
    assert application.outcome == ApplicationOutcome.HIRED
    assert offer.contract is not None
    assert db_session.scalar(select(StageChange).where(StageChange.application_id == application.id,
                                                       StageChange.to_outcome == ApplicationOutcome.HIRED)) is not None


def test_a_declined_offer_allows_a_new_one(db_session):
    founder, application = ready(db_session)
    offer = approved_offer(db_session, founder, application)
    offer_service.send(db_session, offer, founder)
    offer_service.respond(db_session, offer, founder, accepted=False, note="Test: took another job")
    assert offer.status == OfferStatus.DECLINED
    assert application.outcome == ApplicationOutcome.ACTIVE
    again = offer_service.select_candidate(db_session, application, founder)
    assert again.id != offer.id


def test_withdrawing_cancels_the_unsent_email(db_session):
    founder, application = ready(db_session)
    offer = approved_offer(db_session, founder, application)
    offer_service.send(db_session, offer, founder)
    offer_service.withdraw(db_session, offer, founder, "Test: role paused")
    assert offer.status == OfferStatus.WITHDRAWN
    assert offer_email(db_session, application).status == EmailStatus.CANCELLED


def test_the_offer_from_the_pages(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    interviewed(db_session, founder, application)

    assert client.post(f"/applications/{application.id}/select", data={"note": ""},
                       follow_redirects=False).status_code == 303
    offer = offer_service.current_offer(db_session, application)
    data = {"compensation": PAY, "start_date": next_week(), "response_deadline": in_ist(72), "terms": ""}
    assert client.post(f"/offers/{offer.id}/edit", data=data, follow_redirects=False).status_code == 303
    for action in ("approve", "send", "accept"):
        assert client.post(f"/offers/{offer.id}/{action}", follow_redirects=False).status_code == 303
    db_session.expire_all()
    assert application.outcome == ApplicationOutcome.HIRED