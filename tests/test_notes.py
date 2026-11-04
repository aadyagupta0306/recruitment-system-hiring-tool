from services import applications as application_service
from services import pipeline
from services import tasks as task_service
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_tasks import BASE, setup


def test_note_from_the_application_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    response = client.post(f"/applications/{application.id}/note", data={"note": "Test note: strong reels"})
    assert response.status_code == 200
    assert "Test note: strong reels" in response.text
    db_session.expire_all()
    assert application.note == "Test note: strong reels"


def test_a_move_note_becomes_the_note(db_session):
    founder, application, _ = setup(db_session)
    stage = pipeline.next_stage(application)
    pipeline.move_to_stage(db_session, application, stage, founder, reason="Test shortlisted for colour sense")
    assert application.note == "Test shortlisted for colour sense"


def test_sending_a_task_keeps_the_note(db_session):
    founder, application, brief = setup(db_session)
    application_service.set_note(db_session, application, "Test keep this", founder)
    task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    assert application.note == "Test keep this"

def test_the_candidates_search_finds_notes(db_session):
    from services import candidates as candidate_service

    founder, application, _ = setup(db_session)
    application_service.set_note(db_session, application, "Test talent pool: zebra-stripe reels", founder)
    rows, total = candidate_service.search(db_session, candidate_service.Filters(q="zebra-stripe"))
    assert [r.id for r in rows] == [application.id]
    assert total == 1