import pytest

from models import Application, Candidate
from models.enums import RecordStatus, StageType
from services import roles as role_service
from services import rounds as round_service
from services import workflow
from services.roles import RoleInput
from services.rounds import RoundInput
from services.workflow import WorkflowError
from tests.factories import make_published_form, make_user


def setup_round(db):
    founder = make_user(db)
    role = role_service.create_role(db, RoleInput.from_form({
        "title": "Test Workflow Role", "employment_type": "intern",
        "default_task_policy": "required", "owner_id": str(founder.id)}), actor=founder)
    hiring_round = round_service.create_round(
        db, role, RoundInput.from_form({"name": "Test Workflow Round"}), actor=founder)
    return founder, hiring_round


def names(hiring_round):
    return [s.name for s in workflow.ordered_stages(hiring_round)]


def stage(hiring_round, name):
    return next(s for s in hiring_round.stages if s.name == name)


def test_new_stage_goes_just_before_decision(db_session):
    founder, hiring_round = setup_round(db_session)
    workflow.add_stage(db_session, hiring_round, "Portfolio call", "custom", actor=founder)
    assert names(hiring_round) == ["Review", "Shortlisted", "Trial task", "Interview", "Portfolio call", "Decision"]
    assert [s.position for s in workflow.ordered_stages(hiring_round)] == [1, 2, 3, 4, 5, 6]


def test_stage_names_must_be_unique(db_session):
    founder, hiring_round = setup_round(db_session)
    with pytest.raises(WorkflowError):
        workflow.add_stage(db_session, hiring_round, "review", "custom", actor=founder)


def test_task_can_move_after_the_interview(db_session):
    founder, hiring_round = setup_round(db_session)
    workflow.move_stage(db_session, stage(hiring_round, "Trial task"), "down", actor=founder)
    assert names(hiring_round) == ["Review", "Shortlisted", "Interview", "Trial task", "Decision"]


def test_first_stage_cannot_move_up(db_session):
    founder, hiring_round = setup_round(db_session)
    with pytest.raises(WorkflowError):
        workflow.move_stage(db_session, stage(hiring_round, "Review"), "up", actor=founder)


def test_stage_can_be_renamed_and_retyped(db_session):
    founder, hiring_round = setup_round(db_session)
    shortlisted = stage(hiring_round, "Shortlisted")
    workflow.update_stage(db_session, shortlisted, "Portfolio check", "custom", actor=founder)
    assert shortlisted.name == "Portfolio check"
    assert shortlisted.stage_type == StageType.CUSTOM


def test_removing_a_stage_renumbers_the_rest(db_session):
    founder, hiring_round = setup_round(db_session)
    workflow.remove_stage(db_session, stage(hiring_round, "Shortlisted"), actor=founder)
    assert names(hiring_round) == ["Review", "Trial task", "Interview", "Decision"]
    assert [s.position for s in workflow.ordered_stages(hiring_round)] == [1, 2, 3, 4]


def test_stage_with_applications_cannot_be_removed(db_session):
    founder, hiring_round = setup_round(db_session)
    _, version = make_published_form(db_session, hiring_round)
    db_session.add(Application(
        candidate=Candidate(full_name="Test Candidate", email="cand@test.being", phone="9000000001"),
        hiring_round=hiring_round, form_version=version, current_stage=stage(hiring_round, "Review"),
    ))
    db_session.flush()
    with pytest.raises(WorkflowError):
        workflow.remove_stage(db_session, stage(hiring_round, "Review"), actor=founder)


def test_last_stage_cannot_be_removed(db_session):
    founder, hiring_round = setup_round(db_session)
    for s in workflow.ordered_stages(hiring_round)[:-1]:
        workflow.remove_stage(db_session, s, actor=founder)
    with pytest.raises(WorkflowError):
        workflow.remove_stage(db_session, hiring_round.stages[0], actor=founder)


def test_archived_round_workflow_is_locked(db_session):
    founder, hiring_round = setup_round(db_session)
    hiring_round.status = RecordStatus.ARCHIVED
    with pytest.raises(WorkflowError):
        workflow.add_stage(db_session, hiring_round, "Extra", "custom", actor=founder)