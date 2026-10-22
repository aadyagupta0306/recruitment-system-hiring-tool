from sqlalchemy import select

from models import HiringRound
from services import roles as role_service
from services import rounds as round_service
from services.roles import RoleInput
from services.rounds import RoundInput


def _make_role(db_session, founder):
    data = RoleInput.from_form({"title": "Test Round Role", "employment_type": "intern",
                                "default_task_policy": "required", "owner_id": str(founder.id)})
    return role_service.create_role(db_session, data, actor=founder)


def _make_round(db_session, role, founder, name="Test Page Round"):
    data = RoundInput.from_form({"name": name, "closes_on": "2030-11-15"})
    return round_service.create_round(db_session, role, data, actor=founder)


def test_new_round_form_loads(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder)
    response = client.get(f"/roles/{role.id}/rounds/new")
    assert response.status_code == 200
    assert "Create round" in response.text


def test_creating_a_round_through_the_form(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder)
    response = client.post(f"/roles/{role.id}/rounds/new", data={
        "name": "Test Nov Round", "opens_on": "2030-11-01", "closes_on": "2030-11-15",
        "response_days": "5", "task_policy": "inherit", "interview_rounds": "inherit",
    }, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/rounds/")
    hiring_round = db_session.scalar(select(HiringRound).where(HiringRound.name == "Test Nov Round"))
    assert len(hiring_round.stages) == 5


def test_invalid_round_form_shows_errors(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder)
    response = client.post(f"/roles/{role.id}/rounds/new", data={"name": ""})
    assert response.status_code == 400
    assert "Give the round a name" in response.text


def test_round_page_shows_workflow_and_actions(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round = _make_round(db_session, _make_role(db_session, founder), founder)
    response = client.get(f"/rounds/{hiring_round.id}")
    assert response.status_code == 200
    assert "Trial task" in response.text
    assert "Open round" in response.text


def test_role_page_lists_its_rounds(signed_in_client, db_session):
    client, founder = signed_in_client
    role = _make_role(db_session, founder)
    _make_round(db_session, role, founder, name="Test Listed Round")
    response = client.get(f"/roles/{role.id}")
    assert "Test Listed Round" in response.text