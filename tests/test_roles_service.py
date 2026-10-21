import pytest
from sqlalchemy import select

from models import AuditLog, HiringRound
from models.enums import RecordStatus, TaskPolicy
from services import roles as role_service
from services.roles import RoleInput, RoleValidationError
from tests.factories import make_user


def form(**overrides):
    values = {
        "title": "Test Graphic Designer", "employment_type": "intern",
        "default_task_policy": "required", "default_interview_rounds": "1",
        "compensation_min": "8000", "compensation_max": "12000",
        "compensation_unit": "per month", "portfolio_required": True,
    }
    values.update(overrides)
    return values


def test_new_role_starts_as_draft_and_is_audited(db_session):
    founder = make_user(db_session)
    role = role_service.create_role(db_session, RoleInput.from_form(form(owner_id=str(founder.id))), actor=founder)

    assert role.status == RecordStatus.DRAFT
    assert role.default_task_policy == TaskPolicy.REQUIRED
    log = db_session.scalar(
        select(AuditLog).where(AuditLog.entity_type == "job_role", AuditLog.entity_id == role.id)
    )
    assert log.action == "job_role.created"
    assert log.actor_id == founder.id


def test_title_is_required():
    with pytest.raises(RoleValidationError) as exc:
        RoleInput.from_form(form(title="   "))
    assert "title" in exc.value.errors


def test_pay_range_must_make_sense():
    with pytest.raises(RoleValidationError) as exc:
        RoleInput.from_form(form(compensation_min="20000", compensation_max="10000"))
    assert "compensation_max" in exc.value.errors


def test_full_time_roles_default_to_two_interview_rounds():
    data = RoleInput.from_form(form(employment_type="full_time", default_interview_rounds=""))
    assert data.default_interview_rounds == 2


def test_list_hides_archived_roles_and_counts_open_rounds(db_session):
    founder = make_user(db_session)
    live = role_service.create_role(db_session, RoleInput.from_form(form(title="Test Live Role")), actor=founder)
    old = role_service.create_role(db_session, RoleInput.from_form(form(title="Test Archived Role")), actor=founder)
    old.status = RecordStatus.ARCHIVED
    db_session.add(HiringRound(name="Round 1", job_role=live, status=RecordStatus.OPEN))
    db_session.flush()

    titles = [row.role.title for row in role_service.list_roles(db_session)]
    assert "Test Live Role" in titles
    assert "Test Archived Role" not in titles

    live_row = next(row for row in role_service.list_roles(db_session) if row.role.title == "Test Live Role")
    assert live_row.open_rounds == 1

    archived_titles = [row.role.title for row in role_service.list_roles(db_session, RecordStatus.ARCHIVED)]
    assert "Test Archived Role" in archived_titles