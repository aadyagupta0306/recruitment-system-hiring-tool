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



# ---------- Status changes and editing ----------

from services.roles import RoleActionError  # noqa: E402


def make_role(db_session, founder, **overrides):
    values = form(owner_id=str(founder.id))
    values.update(overrides)
    return role_service.create_role(db_session, RoleInput.from_form(values), actor=founder)


def test_hiring_director_can_open_a_draft_role(db_session):
    director = make_user(db_session)  # factory user is the Hiring Director
    role = make_role(db_session, director)
    role_service.change_status(db_session, role, RecordStatus.OPEN, actor=director)
    assert role.status == RecordStatus.OPEN


def test_other_founders_cannot_change_status(db_session):
    director = make_user(db_session)
    other = make_user(db_session, email="other@test.being")
    other.is_hiring_director = False
    role = make_role(db_session, director)
    with pytest.raises(RoleActionError):
        role_service.change_status(db_session, role, RecordStatus.OPEN, actor=other)


def test_draft_role_cannot_jump_straight_to_closed(db_session):
    director = make_user(db_session)
    role = make_role(db_session, director)
    with pytest.raises(RoleActionError):
        role_service.change_status(db_session, role, RecordStatus.CLOSED, actor=director)


def test_role_needs_an_owner_before_opening(db_session):
    director = make_user(db_session)
    role = make_role(db_session, director, owner_id="")
    with pytest.raises(RoleActionError):
        role_service.change_status(db_session, role, RecordStatus.OPEN, actor=director)


def test_editing_a_role_is_audited(db_session):
    director = make_user(db_session)
    role = make_role(db_session, director)
    role_service.update_role(db_session, role, RoleInput.from_form(form(title="Test Senior Designer")), actor=director)
    assert role.title == "Test Senior Designer"
    log = db_session.scalar(select(AuditLog).where(AuditLog.action == "job_role.updated",
                                                   AuditLog.entity_id == role.id))
    assert log.before["title"] == "Test Graphic Designer"
    assert log.after["title"] == "Test Senior Designer"



def test_duplicating_a_role_copies_its_setup_as_a_draft(db_session):
    director = make_user(db_session)
    source = make_role(db_session, director)
    role_service.change_status(db_session, source, RecordStatus.OPEN, actor=director)

    copy = role_service.duplicate_role(db_session, source, actor=director)

    assert copy.id != source.id
    assert copy.title == "Test Graphic Designer (copy)"
    assert copy.status == RecordStatus.DRAFT
    assert copy.owner_id == source.owner_id
    assert copy.default_task_policy == source.default_task_policy
    assert copy.rounds == []
    log = db_session.scalar(select(AuditLog).where(AuditLog.action == "job_role.duplicated",
                                                   AuditLog.entity_id == copy.id))
    assert log.note == f"Copied from role #{source.id}"