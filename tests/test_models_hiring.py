from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from models import Contract, Interview, InterviewFeedback, InterviewParticipant, Offer
from models.enums import (
    ContractStatus,
    InterviewRecommendation,
    InterviewStatus,
    OfferStatus,
)
from tests.factories import make_application, make_user


def test_rescheduling_updates_the_same_interview(db_session):
    application = make_application(db_session)
    start = datetime.now(timezone.utc) + timedelta(days=2)
    interview = Interview(
        application=application,
        status=InterviewStatus.SCHEDULED,
        scheduled_start=start,
        scheduled_end=start + timedelta(minutes=30),
    )
    db_session.add(interview)
    db_session.flush()

    new_start = start + timedelta(days=1)
    interview.scheduled_start = new_start
    interview.scheduled_end = new_start + timedelta(minutes=30)
    interview.reschedule_count += 1
    db_session.flush()

    assert interview.reschedule_count == 1
    assert interview.scheduled_start == new_start


def test_only_one_active_interview_per_round(db_session):
    application = make_application(db_session)
    db_session.add(Interview(application=application, round_number=1))
    db_session.flush()

    db_session.add(Interview(application=application, round_number=1))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_cancelled_interview_can_be_replaced(db_session):
    application = make_application(db_session)
    old = Interview(application=application, round_number=1, status=InterviewStatus.CANCELLED)
    new = Interview(application=application, round_number=1)
    db_session.add_all([old, new])
    db_session.flush()
    assert new.id is not None


def test_scheduled_interview_needs_a_time(db_session):
    application = make_application(db_session)
    db_session.add(Interview(application=application, status=InterviewStatus.SCHEDULED))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_each_interviewer_gives_feedback_once(db_session):
    application = make_application(db_session)
    founder = make_user(db_session)
    interview = Interview(application=application, status=InterviewStatus.COMPLETED)
    interview.participants.append(InterviewParticipant(user=founder))
    interview.feedback.append(InterviewFeedback(
        interviewer=founder,
        recommendation=InterviewRecommendation.HIRE,
        notes="Strong portfolio walkthrough",
    ))
    db_session.add(interview)
    db_session.flush()

    db_session.add(InterviewFeedback(
        interview_id=interview.id,
        interviewer_id=founder.id,
        recommendation=InterviewRecommendation.MAYBE,
    ))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_offer_requires_a_selection_approver(db_session):
    application = make_application(db_session)
    db_session.add(Offer(application=application))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_offer_cannot_be_sent_without_approval(db_session):
    application = make_application(db_session)
    founder = make_user(db_session)
    db_session.add(Offer(
        application=application,
        selection_approved_by=founder,
        status=OfferStatus.SENT,  # no offer_approved_by
    ))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_offer_acceptance_and_contract_are_tracked_separately(db_session):
    application = make_application(db_session)
    director = make_user(db_session)
    now = datetime.now(timezone.utc)
    offer = Offer(
        application=application,
        selection_approved_by=director,
        offer_approved_by=director,
        offer_approved_at=now,
        status=OfferStatus.ACCEPTED,
        sent_at=now,
        responded_at=now,
        compensation="Rs 15,000 / month",
    )
    offer.contract = Contract(status=ContractStatus.PENDING_SIGNATURE)
    db_session.add(offer)
    db_session.flush()

    # Accepted offer stands even though the contract isn't signed yet
    assert offer.status == OfferStatus.ACCEPTED
    assert offer.contract.status == ContractStatus.PENDING_SIGNATURE

    # Marking it signed without a date is blocked
    offer.contract.status = ContractStatus.SIGNED
    with pytest.raises(IntegrityError):
        db_session.flush()