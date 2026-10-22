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



from services import workflow  # noqa: E402


def test_edit_round_page_shows_current_values(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round = _make_round(db_session, _make_role(db_session, founder), founder)
    response = client.get(f"/rounds/{hiring_round.id}/edit")
    assert response.status_code == 200
    assert "Save changes" in response.text
    assert "Test Page Round" in response.text


def test_editing_a_round_through_the_form(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round = _make_round(db_session, _make_role(db_session, founder), founder)
    response = client.post(f"/rounds/{hiring_round.id}/edit", data={
        "name": "Test Edited Round", "closes_on": "2030-12-01", "response_days": "3",
        "task_policy": "inherit", "interview_rounds": "inherit",
    }, follow_redirects=False)
    assert response.status_code == 303
    db_session.refresh(hiring_round)
    assert hiring_round.name == "Test Edited Round"
    assert hiring_round.response_days == 3


def test_adding_a_stage_returns_the_updated_workflow_card(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round = _make_round(db_session, _make_role(db_session, founder), founder)
    response = client.post(f"/rounds/{hiring_round.id}/stages",
                           data={"name": "Test Portfolio call", "stage_type": "custom"})
    assert response.status_code == 200
    assert 'id="workflow"' in response.text
    assert "Test Portfolio call" in response.text


def test_moving_a_stage_through_the_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round = _make_round(db_session, _make_role(db_session, founder), founder)
    task = next(s for s in hiring_round.stages if s.name == "Trial task")
    response = client.post(f"/stages/{task.id}/move", data={"direction": "down"})
    assert response.status_code == 200
    db_session.expire_all()
    assert [s.name for s in workflow.ordered_stages(hiring_round)] == [
        "Review", "Shortlisted", "Interview", "Trial task", "Decision"]


def test_workflow_rule_problems_show_inside_the_card(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round = _make_round(db_session, _make_role(db_session, founder), founder)
    response = client.post(f"/rounds/{hiring_round.id}/stages",
                           data={"name": "Review", "stage_type": "review"})
    assert response.status_code == 200
    assert "already a stage" in response.text



def test_duplicating_a_round_from_its_page(signed_in_client, db_session):
    client, founder = signed_in_client
    source = _make_round(db_session, _make_role(db_session, founder), founder)
    response = client.post(f"/rounds/{source.id}/duplicate", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/rounds/")
    assert response.headers["location"] != f"/rounds/{source.id}"
    copy = db_session.scalar(select(HiringRound).where(HiringRound.name == "Test Page Round (copy)"))
    assert len(copy.stages) == len(source.stages)