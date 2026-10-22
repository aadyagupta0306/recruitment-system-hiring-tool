from models.enums import SystemField
from services import forms, lookups
from services import roles as role_service
from services import rounds as round_service
from services.roles import RoleInput
from services.rounds import RoundInput


def _round(db, founder):
    role = role_service.create_role(db, RoleInput.from_form({
        "title": "Test Builder Role", "employment_type": "intern", "default_task_policy": "required",
        "owner_id": str(founder.id), "portfolio_required": True}), actor=founder)
    return round_service.create_round(db, role, RoundInput.from_form({"name": "Test Builder Round"}), actor=founder)


def _form(db, founder):
    return forms.create_form(db, _round(db, founder), actor=founder)


def test_creating_a_form_from_the_round_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round = _round(db_session, founder)
    assert "Create form" in client.get(f"/rounds/{hiring_round.id}").text

    response = client.post(f"/rounds/{hiring_round.id}/form", follow_redirects=False)
    form = forms.get_form(db_session, hiring_round)
    assert response.status_code == 303
    assert response.headers["location"] == f"/forms/{form.id}"
    assert "Open form builder" in client.get(f"/rounds/{hiring_round.id}").text


def test_builder_shows_the_required_questions(signed_in_client, db_session):
    client, founder = signed_in_client
    form = _form(db_session, founder)
    response = client.get(f"/forms/{form.id}")
    assert response.status_code == 200
    assert "Resume / CV" in response.text
    assert "Publish v1" in response.text


def test_adding_a_question_returns_the_updated_card(signed_in_client, db_session):
    client, founder = signed_in_client
    version = forms.draft_version(_form(db_session, founder))
    response = client.post(f"/form-versions/{version.id}/questions", data={
        "question_type": "long_text", "label": "Test why BEING", "is_required": "on"})
    assert response.status_code == 200
    assert 'id="questions"' in response.text
    assert "Test why BEING" in response.text


def test_invalid_question_keeps_what_was_typed(signed_in_client, db_session):
    client, founder = signed_in_client
    version = forms.draft_version(_form(db_session, founder))
    response = client.post(f"/form-versions/{version.id}/questions", data={
        "question_type": "dropdown", "label": "Test pick one", "options_text": "Only one"})
    assert "at least two choices" in response.text
    assert 'value="Test pick one"' in response.text


def test_editing_a_required_question_wording(signed_in_client, db_session):
    client, founder = signed_in_client
    version = forms.draft_version(_form(db_session, founder))
    email = next(q for q in version.questions if q.system_key == SystemField.EMAIL)
    response = client.post(f"/questions/{email.id}/edit", data={"label": "Test your best email"})
    assert response.status_code == 200
    assert "Test your best email" in response.text


def test_required_questions_cannot_be_removed_from_the_page(signed_in_client, db_session):
    client, founder = signed_in_client
    version = forms.draft_version(_form(db_session, founder))
    email = next(q for q in version.questions if q.system_key == SystemField.EMAIL)
    response = client.post(f"/questions/{email.id}/delete")
    assert "required on every application" in response.text


def test_publishing_from_the_page(signed_in_client, db_session):
    client, founder = signed_in_client
    lookups.ensure_defaults(db_session)
    form = _form(db_session, founder)
    response = client.post(f"/forms/{form.id}/publish", follow_redirects=False)
    assert response.status_code == 303
    db_session.expire_all()
    assert forms.published_version(form) is not None
    assert "Live (v1)" in client.get(f"/forms/{form.id}").text



def test_closing_the_form_from_the_builder(signed_in_client, db_session):
    client, founder = signed_in_client
    lookups.ensure_defaults(db_session)
    form = _form(db_session, founder)
    forms.publish(db_session, forms.draft_version(form), actor=founder)

    response = client.post(f"/forms/{form.id}/close", follow_redirects=False)
    assert response.status_code == 303
    db_session.expire_all()
    assert forms.published_version(form) is None
    assert "Reopen v1" in client.get(f"/forms/{form.id}").text