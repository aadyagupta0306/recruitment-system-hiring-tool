import pytest
from sqlalchemy.exc import IntegrityError

from models import HiringRound, JobRole, User, WorkflowStage
from models.enums import EmploymentType, RecordStatus, StageType, TaskPolicy


def make_founder(db_session, email="director@test.being"):
    user = User(full_name="Test Director", email=email, is_hiring_director=True)
    db_session.add(user)
    db_session.flush()
    return user


def test_create_role_with_round_and_stages(db_session):
    owner = make_founder(db_session)
    role = JobRole(
        title="Graphic Designer",
        employment_type=EmploymentType.INTERN,
        owner=owner,
        default_task_policy=TaskPolicy.REQUIRED,
    )
    hiring_round = HiringRound(name="GD Interns - Nov 2026", job_role=role)
    hiring_round.stages = [
        WorkflowStage(name="Review", position=1, stage_type=StageType.REVIEW),
        WorkflowStage(name="Trial Task", position=2, stage_type=StageType.TASK),
        WorkflowStage(name="Interview", position=3, stage_type=StageType.INTERVIEW),
    ]
    db_session.add(role)
    db_session.flush()

    assert role.id is not None
    assert role.status == RecordStatus.DRAFT
    assert role.owner.email == "director@test.being"
    assert len(hiring_round.public_token) >= 16
    assert [s.name for s in hiring_round.stages] == ["Review", "Trial Task", "Interview"]
    assert hiring_round.task_policy is None  # inherits the role's default


def test_same_role_can_have_two_concurrent_rounds(db_session):
    role = JobRole(title="Video Editor", employment_type=EmploymentType.FREELANCER)
    round_1 = HiringRound(name="Round 1", job_role=role, status=RecordStatus.OPEN)
    round_2 = HiringRound(name="Round 2", job_role=role, status=RecordStatus.OPEN)
    db_session.add(role)
    db_session.flush()

    assert len(role.rounds) == 2
    assert round_1.public_token != round_2.public_token


def test_user_email_must_be_unique(db_session):
    make_founder(db_session, "same@test.being")
    with pytest.raises(IntegrityError):
        make_founder(db_session, "same@test.being")