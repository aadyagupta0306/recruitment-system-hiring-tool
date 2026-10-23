import pytest
from sqlalchemy import select

from models import AuditLog, StageChange
from models.enums import ApplicationOutcome, SystemField
from services import pipeline
from services.pipeline import PipelineError
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round

S = SystemField


def setup(db):
    founder = make_user(db)
    hiring_round, version = live_round(db, founder=founder)
    application = submit(db, hiring_round, version).application
    return founder, hiring_round, version, application


def test_moving_records_history_and_audit(db_session):
    founder, hiring_round, _, application = setup(db_session)
    stages = pipeline.ordered_stages(hiring_round)
    pipeline.move_to_stage(db_session, application, stages[1], actor=founder, reason="Strong portfolio")

    assert application.current_stage_id == stages[1].id
    history = db_session.scalars(select(StageChange).where(StageChange.application_id == application.id)
                                 .order_by(StageChange.id)).all()
    assert len(history) == 2  # applied + this move
    assert history[-1].changed_by_id == founder.id
    assert history[-1].reason == "Strong portfolio"
    log = db_session.scalar(select(AuditLog).where(AuditLog.action == "application.stage_changed",
                                                   AuditLog.entity_id == application.id))
    assert log.after == {"stage": stages[1].name}


def test_cannot_move_into_another_rounds_stage(db_session):
    founder, _, _, application = setup(db_session)
    other_round, _ = live_round(db_session, founder=founder)
    with pytest.raises(PipelineError):
        pipeline.move_to_stage(db_session, application, pipeline.ordered_stages(other_round)[1], actor=founder)


def test_only_active_applications_can_move(db_session):
    founder, hiring_round, _, application = setup(db_session)
    application.outcome = ApplicationOutcome.ON_HOLD
    with pytest.raises(PipelineError):
        pipeline.move_to_stage(db_session, application, pipeline.ordered_stages(hiring_round)[1], actor=founder)


def test_moving_to_the_same_stage_is_refused(db_session):
    founder, _, _, application = setup(db_session)
    with pytest.raises(PipelineError):
        pipeline.move_to_stage(db_session, application, application.current_stage, actor=founder)


def test_board_groups_by_stage_and_leaves_out_closed_outcomes(db_session):
    founder, hiring_round, version, first = setup(db_session)
    second = submit(db_session, hiring_round, version,
                    overrides={S.EMAIL: "two@example.com", S.PHONE: "+91 90000 00002"}).application
    third = submit(db_session, hiring_round, version,
                   overrides={S.EMAIL: "three@example.com", S.PHONE: "+91 90000 00003"}).application
    stages = pipeline.ordered_stages(hiring_round)
    pipeline.move_to_stage(db_session, second, stages[1], actor=founder)
    third.outcome = ApplicationOutcome.REJECTED
    db_session.flush()

    board = pipeline.build_board(db_session, hiring_round)
    assert [c.application.id for c in board.columns[0].cards] == [first.id]
    assert [c.application.id for c in board.columns[1].cards] == [second.id]
    assert board.closed == {"rejected": 1}
    assert board.columns[0].cards[0].next.id == stages[1].id


def test_pipeline_page_shows_stages_and_candidates(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    submit(db_session, hiring_round, version)
    response = client.get(f"/rounds/{hiring_round.id}/pipeline")
    assert response.status_code == 200
    assert "Shortlisted" in response.text
    assert "Test Candidate" in response.text


def test_moving_from_the_board_returns_the_updated_board(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    target = pipeline.ordered_stages(hiring_round)[1]

    response = client.post(f"/applications/{application.id}/move",
                           data={"stage_id": str(target.id), "view": "board"})
    assert response.status_code == 200
    assert 'id="board"' in response.text
    db_session.expire_all()
    assert application.current_stage_id == target.id


def test_moving_from_the_application_page_shows_in_history(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    target = pipeline.ordered_stages(hiring_round)[1]

    response = client.post(f"/applications/{application.id}/move",
                           data={"stage_id": str(target.id), "reason": "Great work", "view": "application"},
                           follow_redirects=False)
    assert response.status_code == 303
    page = client.get(f"/applications/{application.id}").text
    assert "Review → Shortlisted" in page
    assert "Great work" in page