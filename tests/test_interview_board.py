from services import dashboard, interview_board, pipeline
from services import interview_portal as portal
from services import interviews as interview_service
from services import offers as offer_service
from tests.test_interview_feedback import as_if_it_happened, panel_of_two
from tests.test_interviews import form
from tests.test_offers import ready, terms
from tests.test_tasks import BASE, setup


def apps(rows):
    return {row.application.id for row in rows}


def test_upcoming_shows_whose_panel_it_is(db_session):
    founder, _, interview = panel_of_two(db_session)
    row = next(r for r in interview_board.upcoming(db_session, founder) if r.application.id == interview.application_id)
    assert row.mine


def test_waiting_and_reschedule_requests(db_session):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(db_session, application, founder, form(founder), base_url=BASE)
    assert application.id in apps(interview_board.waiting(db_session))
    portal.request_reschedule(db_session, interview, "Test: any time Friday after 4 PM")
    assert application.id in apps(interview_board.reschedule_requests(db_session))


def test_wrap_up_until_all_feedback_is_in(db_session):
    founder, other, interview = panel_of_two(db_session)
    as_if_it_happened(db_session, interview)
    application_id = interview.application_id
    assert application_id in apps(interview_board.wrap_up(db_session))  # not marked yet
    interview_service.mark_outcome(db_session, interview, founder, "completed")
    interview_service.save_feedback(db_session, interview, founder, "hire", "")
    assert application_id in apps(interview_board.wrap_up(db_session))  # other founder still to give feedback
    interview_service.save_feedback(db_session, interview, other, "maybe", "")
    assert application_id not in apps(interview_board.wrap_up(db_session))


def test_offers_and_contracts_lists(db_session):
    founder, application = ready(db_session)
    offer = offer_service.select_candidate(db_session, application, founder)
    offer_service.save_terms(db_session, offer, founder, terms())
    offer_service.submit(db_session, offer, founder)
    assert application.id in apps(interview_board.offers(db_session))

    offer_service.approve(db_session, offer, founder)
    offer_service.send(db_session, offer, founder)
    offer_service.respond(db_session, offer, founder, accepted=True)
    assert application.id in apps(interview_board.contracts(db_session))


def test_dashboard_counts_interviews_this_week(db_session):
    before = dashboard.build(db_session).interviews_this_week
    panel_of_two(db_session)  # an interview 48 hours from now
    assert dashboard.build(db_session).interviews_this_week == before + 1


def test_the_board_shows_interview_badges(db_session):
    founder, _, interview = panel_of_two(db_session)
    application = interview.application

    def badge():
        board = pipeline.build_board(db_session, application.hiring_round)
        return next(c.interview for col in board.columns for c in col.cards if c.application.id == application.id)

    assert badge()[0].startswith("Interview ")
    as_if_it_happened(db_session, interview)
    interview_service.mark_outcome(db_session, interview, founder, "completed")
    assert badge() == ("Interviewed", "ok")


def test_the_interviews_page(signed_in_client):
    client, _ = signed_in_client
    for key, _ in interview_board.TABS:
        assert client.get(f"/interviews?tab={key}").status_code == 200
    assert client.get("/interviews?tab=upcoming&mine=1").status_code == 200