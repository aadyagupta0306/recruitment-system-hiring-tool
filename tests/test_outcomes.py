import pytest
from sqlalchemy import select

from models import AuditLog, StageChange
from models.enums import ApplicationOutcome as O
from models.enums import LookupCategory
from services import lookups, outcomes, pipeline
from services.outcomes import OutcomeError
from tests.test_application_page import _two_in_review
from tests.test_pipeline import setup


def a_reason(db):
    return lookups.list_options(db, LookupCategory.REJECTION_REASON, active_only=True)[0]


def test_rejecting_needs_a_reason(db_session):
    founder, _, _, application = setup(db_session)
    with pytest.raises(OutcomeError):
        outcomes.change_outcome(db_session, application, O.REJECTED, actor=founder)


def test_rejecting_records_the_reason_history_and_audit(db_session):
    founder, hiring_round, _, application = setup(db_session)
    reason = a_reason(db_session)
    outcomes.change_outcome(db_session, application, O.REJECTED, actor=founder,
                            reason_id=reason.id, note="Test note")

    assert application.outcome == O.REJECTED
    assert application.rejection_reason_id == reason.id
    assert application.rejection_note == "Test note"
    last = db_session.scalars(select(StageChange).where(StageChange.application_id == application.id)
                              .order_by(StageChange.id.desc())).first()
    assert (last.from_outcome, last.to_outcome) == (O.ACTIVE, O.REJECTED)
    assert last.reason == f"{reason.label}: Test note"
    assert db_session.scalar(select(AuditLog).where(AuditLog.action == "application.outcome_changed",
                                                    AuditLog.entity_id == application.id)) is not None
    assert pipeline.build_board(db_session, hiring_round).closed == {"rejected": 1}


def test_hidden_reasons_cannot_be_used(db_session):
    founder, _, _, application = setup(db_session)
    reason = a_reason(db_session)
    reason.is_active = False
    with pytest.raises(OutcomeError):
        outcomes.change_outcome(db_session, application, O.REJECTED, actor=founder, reason_id=reason.id)


def test_reactivating_clears_the_rejection(db_session):
    founder, _, _, application = setup(db_session)
    outcomes.change_outcome(db_session, application, O.REJECTED, actor=founder, reason_id=a_reason(db_session).id)
    outcomes.change_outcome(db_session, application, O.ACTIVE, actor=founder)

    assert application.outcome == O.ACTIVE
    assert application.rejection_reason_id is None
    assert pipeline.history_for(application)[0]["text"] == "Reactivated"


def test_hired_cannot_be_set_by_hand(db_session):
    founder, _, _, application = setup(db_session)
    with pytest.raises(OutcomeError):
        outcomes.change_outcome(db_session, application, O.HIRED, actor=founder)


def test_only_allowed_changes_are_possible(db_session):
    founder, _, _, application = setup(db_session)
    outcomes.change_outcome(db_session, application, O.WITHDRAWN, actor=founder)
    with pytest.raises(OutcomeError):  # withdrawn can only be reactivated
        outcomes.change_outcome(db_session, application, O.REJECTED, actor=founder,
                                reason_id=a_reason(db_session).id)

    outcomes.change_outcome(db_session, application, O.ACTIVE, actor=founder)
    outcomes.change_outcome(db_session, application, O.REJECTED, actor=founder, reason_id=a_reason(db_session).id)
    outcomes.change_outcome(db_session, application, O.TALENT_POOL, actor=founder)
    assert application.outcome == O.TALENT_POOL


def test_rejecting_from_the_page_moves_to_the_next_person(signed_in_client, db_session):
    client, founder = signed_in_client
    _, first, second = _two_in_review(db_session, founder)
    response = client.post(f"/applications/{first.id}/outcome", data={
        "outcome": "rejected", "reason_id": str(a_reason(db_session).id)}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/applications/{second.id}"
    assert "has been rejected" in client.get(response.headers["location"]).text


def test_page_offers_decisions_and_shows_them_in_history(signed_in_client, db_session):
    client, founder = signed_in_client
    _, first, _ = _two_in_review(db_session, founder)
    assert "Save decision" in client.get(f"/applications/{first.id}").text

    client.post(f"/applications/{first.id}/outcome", data={"outcome": "on_hold", "note": "Test waiting"})
    page = client.get(f"/applications/{first.id}").text
    assert "is on hold" in page
    assert "Marked on hold" in page
    assert "Reactivate" in page