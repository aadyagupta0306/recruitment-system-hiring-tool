import pytest
from sqlalchemy import select

from models import AuditLog
from models.enums import RecordStatus, TaskPolicy
from services import roles as role_service
from services import rounds as round_service
from services.clock import IST
from services.roles import RoleInput
from services.rounds import RoundActionError, RoundInput, RoundValidationError
from tests.factories import make_user


def make_role(db, founder, **overrides):
    values = {"title": "Test Graphic Designer", "employment_type": "intern",
              "default_task_policy": "required", "default_interview_rounds": "1",
              "owner_id": str(founder.id)}
    values.update(overrides)
    return role_service.create_role(db, RoleInput.from_form(values), actor=founder)


def round_form(**overrides):
    values = {"name": "Test Round", "opens_on": "2030-11-01", "closes_on": "2030-11-15",
              "response_days": "5", "task_policy": "inherit", "interview_rounds": "inherit"}
    values.update(overrides)
    return values


def new_round(db, role, founder, **overrides):
    return round_service.create_round(db, role, RoundInput.from_form(round_form(**overrides)), actor=founder)


def test_new_round_gets_a_default_workflow_and_is_audited(db_session):
    founder = make_user(db_session)
    hiring_round = new_round(db_session, make_role(db_session, founder), founder)

    assert hiring_round.status == RecordStatus.DRAFT
    assert [s.name for s in hiring_round.stages] == ["Review", "Shortlisted", "Trial task", "Interview", "Decision"]
    log = db_session.scalar(select(AuditLog).where(AuditLog.action == "hiring_round.created",
                                                   AuditLog.entity_id == hiring_round.id))
    assert log is not None


def test_round_overrides_shape_the_workflow(db_session):
    founder = make_user(db_session)
    hiring_round = new_round(db_session, make_role(db_session, founder), founder,
                             task_policy="not_applicable", interview_rounds="2")

    assert [s.name for s in hiring_round.stages] == [
        "Review", "Shortlisted", "Interview round 1", "Interview round 2", "Decision"]
    assert round_service.effective_task_policy(hiring_round) == TaskPolicy.NOT_APPLICABLE


def test_closing_date_cannot_be_before_opening_date():
    with pytest.raises(RoundValidationError) as exc:
        RoundInput.from_form(round_form(opens_on="2030-11-15", closes_on="2030-11-01"))
    assert "closes_on" in exc.value.errors


def test_round_name_is_required():
    with pytest.raises(RoundValidationError) as exc:
        RoundInput.from_form(round_form(name=" "))
    assert "name" in exc.value.errors


def test_round_closes_at_the_end_of_the_day_in_india(db_session):
    founder = make_user(db_session)
    hiring_round = new_round(db_session, make_role(db_session, founder), founder)
    closes = hiring_round.closes_at.astimezone(IST)
    assert (closes.day, closes.hour, closes.minute) == (15, 23, 59)


def test_round_cannot_open_until_its_role_is_open(db_session):
    founder = make_user(db_session)
    role = make_role(db_session, founder)
    hiring_round = new_round(db_session, role, founder)

    with pytest.raises(RoundActionError):
        round_service.change_status(db_session, hiring_round, RecordStatus.OPEN, actor=founder)

    role_service.change_status(db_session, role, RecordStatus.OPEN, actor=founder)
    round_service.change_status(db_session, hiring_round, RecordStatus.OPEN, actor=founder)
    assert hiring_round.status == RecordStatus.OPEN


def test_other_founders_cannot_open_a_round(db_session):
    director = make_user(db_session)
    other = make_user(db_session, email="other@test.being")
    other.is_hiring_director = False
    role = make_role(db_session, director)
    role_service.change_status(db_session, role, RecordStatus.OPEN, actor=director)
    hiring_round = new_round(db_session, role, director)

    with pytest.raises(RoundActionError):
        round_service.change_status(db_session, hiring_round, RecordStatus.OPEN, actor=other)


def test_round_cannot_open_after_its_closing_date(db_session):
    founder = make_user(db_session)
    role = make_role(db_session, founder)
    role_service.change_status(db_session, role, RecordStatus.OPEN, actor=founder)
    hiring_round = new_round(db_session, role, founder, opens_on="2020-01-01", closes_on="2020-01-10")

    with pytest.raises(RoundActionError):
        round_service.change_status(db_session, hiring_round, RecordStatus.OPEN, actor=founder)


def test_two_rounds_of_one_role_can_be_open_together(db_session):
    founder = make_user(db_session)
    role = make_role(db_session, founder)
    role_service.change_status(db_session, role, RecordStatus.OPEN, actor=founder)
    first = new_round(db_session, role, founder, name="Test Round A")
    second = new_round(db_session, role, founder, name="Test Round B")

    for hiring_round in (first, second):
        round_service.change_status(db_session, hiring_round, RecordStatus.OPEN, actor=founder)
    assert first.status == second.status == RecordStatus.OPEN