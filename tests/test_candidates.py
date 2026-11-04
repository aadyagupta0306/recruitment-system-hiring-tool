from models.enums import ApplicationOutcome, SystemField
from services import candidates as candidate_service
from services.candidates import Filters
from tests.test_applications import submit
from tests.test_apply import live_round

S = SystemField


def other_person(name="Test Zorawar Unique", email="zorawar.test@example.com", phone="+91 91234 56789"):
    return {S.FULL_NAME: name, S.EMAIL: email, S.PHONE: phone}


def ids(rows):
    return {a.id for a in rows}


def test_search_finds_by_name_email_or_phone(db_session):
    hiring_round, version = live_round(db_session)
    target = submit(db_session, hiring_round, version, overrides=other_person()).application
    other = submit(db_session, hiring_round, version).application

    for term in ["Zorawar", "zorawar.test@", "91234"]:
        rows, _ = candidate_service.search(db_session, Filters(q=term))
        assert target.id in ids(rows)
        assert other.id not in ids(rows)


def test_outcome_filter(db_session):
    hiring_round, version = live_round(db_session)
    application = submit(db_session, hiring_round, version).application
    application.outcome = ApplicationOutcome.REJECTED
    db_session.flush()

    rejected, _ = candidate_service.search(db_session, Filters(outcome="rejected"))
    active, _ = candidate_service.search(db_session, Filters(outcome="active"))
    assert application.id in ids(rejected)
    assert application.id not in ids(active)


def test_repeat_applicant_filter(db_session):
    from tests.factories import make_user
    founder = make_user(db_session)
    round_a, version_a = live_round(db_session, founder=founder)
    round_b, version_b = live_round(db_session, founder=founder)
    first = submit(db_session, round_a, version_a).application
    second = submit(db_session, round_b, version_b).application

    rows, _ = candidate_service.search(db_session, Filters(flag="repeat"))
    assert second.id in ids(rows)
    assert first.id not in ids(rows)


def test_possible_duplicate_filter(db_session):
    hiring_round, version = live_round(db_session)
    first = submit(db_session, hiring_round, version).application
    second = submit(db_session, hiring_round, version,
                    overrides={S.EMAIL: "someone.else@example.com"}).application  # same phone

    rows, _ = candidate_service.search(db_session, Filters(flag="duplicate"))
    assert {first.id, second.id} <= ids(rows)


def test_candidates_page_lists_applications(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    submit(db_session, hiring_round, version, overrides=other_person())

    response = client.get("/candidates?q=Zorawar")
    assert response.status_code == 200
    assert "Test Zorawar Unique" in response.text
    assert "Search name, email, phone or note" in response.text  # the full page, with filters


def test_htmx_filtering_returns_only_the_results(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    submit(db_session, hiring_round, version, overrides=other_person())

    response = client.get("/candidates?q=Zorawar", headers={"HX-Request": "true"})
    assert 'id="results"' in response.text
    assert "Test Zorawar Unique" in response.text
    assert "<aside" not in response.text  # no sidebar: just the table