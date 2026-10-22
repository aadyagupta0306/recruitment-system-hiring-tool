from sqlalchemy import select

from models import JobRole
from services import roles as role_service
from services.roles import RoleInput


def test_roles_page_lists_roles(signed_in_client, db_session):
    client, founder = signed_in_client
    data = RoleInput.from_form({"title": "Test Video Editor", "employment_type": "freelancer",
                                "default_task_policy": "required"})
    role_service.create_role(db_session, data, actor=founder)

    response = client.get("/roles")
    assert response.status_code == 200
    assert "Test Video Editor" in response.text


def test_new_role_form_loads(signed_in_client):
    client, _ = signed_in_client
    response = client.get("/roles/new")
    assert response.status_code == 200
    assert "Create role" in response.text


def test_creating_a_role_through_the_form(signed_in_client, db_session):
    client, founder = signed_in_client
    response = client.post("/roles/new", data={
        "title": "Test Social Media Manager", "employment_type": "full_time",
        "default_task_policy": "optional", "default_interview_rounds": "2",
        "owner_id": str(founder.id),
    }, follow_redirects=False)

    assert response.status_code == 303
    role = db_session.scalar(select(JobRole).where(JobRole.title == "Test Social Media Manager"))
    assert role is not None
    assert role.owner_id == founder.id
    assert role.portfolio_required is False  # box wasn't ticked


def test_invalid_form_shows_the_errors(signed_in_client):
    client, _ = signed_in_client
    response = client.post("/roles/new", data={
        "title": "", "employment_type": "intern", "default_task_policy": "optional",
    })
    assert response.status_code == 400
    assert "Give the role a title." in response.text



def _make_role(db_session, founder, title="Test Role Page"):
    data = RoleInput.from_form({"title": title, "employment_type": "intern",
                                "default_task_policy": "optional", "owner_id": str(founder.id)})
    return role_service.create_role(db_session, data, actor=founder)


def test_role_page_shows_status_actions(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder)
    response = client.get(f"/roles/{role.id}")
    assert response.status_code == 200
    assert "Open role" in response.text


def test_opening_a_role_from_its_page(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder)
    response = client.post(f"/roles/{role.id}/status", data={"status": "open"}, follow_redirects=False)
    assert response.status_code == 303
    db_session.refresh(role)
    assert role.status.value == "open"


def test_editing_a_role_through_the_form(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder)
    response = client.post(f"/roles/{role.id}/edit", data={
        "title": "Test Renamed Role", "employment_type": "intern",
        "default_task_policy": "required", "owner_id": str(founder.id),
    }, follow_redirects=False)
    assert response.status_code == 303
    db_session.refresh(role)
    assert role.title == "Test Renamed Role"



def test_duplicating_a_role_from_its_page(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder, title="Test Dup Source")
    response = client.post(f"/roles/{role.id}/duplicate", follow_redirects=False)

    assert response.status_code == 303
    copy = db_session.scalar(select(JobRole).where(JobRole.title == "Test Dup Source (copy)"))
    assert copy is not None
    assert response.headers["location"] == f"/roles/{copy.id}"