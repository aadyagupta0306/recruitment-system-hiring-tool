from models.enums import LookupCategory
from services import lookups


def test_settings_page_shows_all_three_lists(signed_in_client):
    client, _ = signed_in_client
    response = client.get("/settings")
    assert response.status_code == 200
    for title in ["Rejection reasons", "Where did you find this opportunity?", "Whose hiring post did you see?"]:
        assert title in response.text


def test_adding_an_option_returns_the_updated_card(signed_in_client):
    client, _ = signed_in_client
    response = client.post("/settings/lists/source_channel", data={"label": "Test Route Option"})
    assert response.status_code == 200
    assert 'id="list-source_channel"' in response.text
    assert "Test Route Option" in response.text


def test_duplicate_option_shows_a_message_in_the_card(signed_in_client, db_session):
    client, founder = signed_in_client
    lookups.add_option(db_session, LookupCategory.SOURCE_POST, "Test Route Dup", actor=founder)
    response = client.post("/settings/lists/source_post", data={"label": "Test Route Dup"})
    assert response.status_code == 200
    assert "already in this list" in response.text


def test_hiding_an_option(signed_in_client, db_session):
    client, founder = signed_in_client
    option = lookups.add_option(db_session, LookupCategory.REJECTION_REASON, "Test Route Hide", actor=founder)
    response = client.post(f"/settings/options/{option.id}/toggle")
    assert response.status_code == 200
    assert "Hidden" in response.text
    db_session.refresh(option)
    assert option.is_active is False