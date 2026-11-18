from datetime import timedelta

from sqlalchemy import select

from models import Notification
from models.enums import TaskStatus
from services import dashboard, pipeline, task_board
from services import task_portal as portal
from services import tasks as task_service
from services.clock import now_utc
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_task_portal import WORK, sent
from tests.test_tasks import BASE, make_brief


def ids(rows):
    return {row.assignment.id for row in rows}


def missed_notes(db, founder):
    return db.scalars(select(Notification).where(Notification.user_id == founder.id,
                                                 Notification.kind == "task_missed")).all()


def test_missed_deadlines_are_marked_once(db_session):
    founder, assignment = sent(db_session)
    assignment.current_deadline = now_utc() - timedelta(hours=1)
    db_session.flush()

    task_board.mark_missed(db_session)
    assert assignment.status == TaskStatus.NOT_SUBMITTED
    assert len(missed_notes(db_session, founder)) == 1
    task_board.mark_missed(db_session)  # running again changes nothing
    assert len(missed_notes(db_session, founder)) == 1
    assert assignment.id in ids(task_board.missed(db_session))


def test_the_grace_period_is_respected(db_session):
    _, assignment = sent(db_session)
    assignment.current_deadline = now_utc() - timedelta(minutes=5)
    db_session.flush()
    task_board.mark_missed(db_session)
    assert assignment.status == TaskStatus.SENT


def test_submitted_work_waits_for_review_until_they_move_on(db_session):
    founder, assignment = sent(db_session)
    assert assignment.id in ids(task_board.waiting(db_session))
    portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")
    assert assignment.id in ids(task_board.to_review(db_session))

    application = assignment.application
    pipeline.move_to_stage(db_session, application, pipeline.next_stage(application), founder)
    assert assignment.id not in ids(task_board.to_review(db_session))


def test_extension_requests_are_listed(db_session):
    _, assignment = sent(db_session)
    portal.request_extension(db_session, assignment, extra_hours=24, reason="Test: exams this week")
    assert assignment.id in ids(task_board.extension_requests(db_session))


def test_the_board_shows_task_badges(db_session):
    _, assignment = sent(db_session)
    application = assignment.application

    def badge():
        board = pipeline.build_board(db_session, application.hiring_round)
        return next(c.task for col in board.columns for c in col.cards if c.application.id == application.id)

    assert badge()[0].startswith("Task due in")
    portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")
    assert badge() == ("Task submitted", "ok")


def test_dashboard_counts_tasks_to_review(db_session):
    _, assignment = sent(db_session)
    before = dashboard.build(db_session).tasks_to_review
    portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")
    assert dashboard.build(db_session).tasks_to_review == before + 1


def test_the_trial_tasks_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    brief = make_brief(db_session, founder, hiring_round.job_role)
    assignment = task_service.send_task(db_session, application, brief, founder, base_url=BASE)
    portal.submit_work(db_session, assignment, uploads=[], links_text=WORK, note="")

    page = client.get("/tasks?tab=review")
    assert page.status_code == 200
    assert f"/applications/{application.id}#trial-task" in page.text