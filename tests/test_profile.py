import pytest
from sqlalchemy import select

from models import AuditLog, DuplicateFlag, EmailMessage
from models.enums import DuplicateStatus, SystemField
from services import candidates as candidate_service
from services.candidates import CandidateError, Filters
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round

S = SystemField
OTHER_EMAIL = {S.FULL_NAME: "Test Same Phone", S.EMAIL: "same.phone@example.com"}


def flagged_pair(db, founder):
    hiring_round, version = live_round(db, founder=founder)
    first = submit(db, hiring_round, version).application
    second = submit(db, hiring_round, version, overrides=OTHER_EMAIL).application  # same phone
    flag = db.scalar(select(DuplicateFlag).where(DuplicateFlag.candidate_id == second.candidate_id))
    return first, second, flag


def test_whatsapp_links_add_the_india_code_when_missing():
    assert candidate_service.whatsapp_link("9876543210") == "https://wa.me/919876543210"
    assert candidate_service.whatsapp_link("+91 98765 43210") == "https://wa.me/919876543210"
    assert candidate_service.whatsapp_link("123") is None


def test_resolving_as_same_person_records_who_and_clears_the_flag(db_session):
    founder = make_user(db_session)
    first, second, flag = flagged_pair(db_session, founder)
    candidate_service.resolve_flag(db_session, flag, DuplicateStatus.SAME_PERSON, actor=founder)

    assert flag.status == DuplicateStatus.SAME_PERSON
    assert flag.resolved_by_id == founder.id and flag.resolved_at is not None
    assert first.candidate_id != second.candidate_id  # still two separate records
    rows, _ = candidate_service.search(db_session, Filters(flag="duplicate"))
    assert second.id not in {a.id for a in rows}
    assert db_session.scalar(select(AuditLog).where(AuditLog.action == "candidate.duplicate_resolved",
                                                    AuditLog.entity_id == flag.id)) is not None


def test_a_flag_can_only_be_resolved_once(db_session):
    founder = make_user(db_session)
    _, _, flag = flagged_pair(db_session, founder)
    candidate_service.resolve_flag(db_session, flag, DuplicateStatus.DIFFERENT_PERSON, actor=founder)
    with pytest.raises(CandidateError):
        candidate_service.resolve_flag(db_session, flag, DuplicateStatus.SAME_PERSON, actor=founder)


def test_whatsapp_toggle_changes_nothing_else(db_session):
    founder = make_user(db_session)
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    stage, outcome = application.current_stage_id, application.outcome
    emails_before = len(db_session.scalars(select(EmailMessage)).all())

    assert candidate_service.toggle_whatsapp(db_session, application, actor=founder) is True
    assert (application.current_stage_id, application.outcome) == (stage, outcome)
    assert len(db_session.scalars(select(EmailMessage)).all()) == emails_before
    assert candidate_service.toggle_whatsapp(db_session, application, actor=founder) is False


def test_profile_lists_every_application_of_the_person(signed_in_client, db_session):
    client, founder = signed_in_client
    round_a, version_a = live_round(db_session, founder=founder)
    round_b, version_b = live_round(db_session, founder=founder)
    application = submit(db_session, round_a, version_a).application
    submit(db_session, round_b, version_b)

    page = client.get(f"/candidates/{application.candidate_id}").text
    assert "2 in total" in page
    assert "Test Public Round" in page


def test_resolving_from_the_profile_page(signed_in_client, db_session):
    client, founder = signed_in_client
    _, second, flag = flagged_pair(db_session, founder)
    assert "Is this the same person?" in client.get(f"/candidates/{second.candidate_id}").text

    response = client.post(f"/duplicate-flags/{flag.id}/resolve",
                           data={"decision": "same_person", "back": str(second.candidate_id)},
                           follow_redirects=False)
    assert response.status_code == 303
    page = client.get(f"/candidates/{second.candidate_id}").text
    assert "Also applied as" in page
    assert "Is this the same person?" not in page


def test_whatsapp_switch_on_the_application_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application

    response = client.post(f"/applications/{application.id}/whatsapp")
    assert response.status_code == 200
    assert 'aria-checked="true"' in response.text
    db_session.expire_all()
    assert application.coordinated_on_whatsapp is True