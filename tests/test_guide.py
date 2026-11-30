from services import guide


def test_every_topic_belongs_to_a_real_section():
    assert all(t.section in guide.SECTION_BY_SLUG for t in guide.TOPICS)
    assert all(guide.topics_for(s.slug) for s in guide.SECTIONS)  # no empty sections


def test_each_page_points_to_the_right_help():
    assert guide.help_for("/") == "/help/getting-started#dashboard"
    assert guide.help_for("/tasks") == "/help/tasks"
    assert guide.help_for("/settings/emails") == "/help/emails#templates"
    assert guide.help_for("/rounds/5/pipeline") == "/help/reviewing#board"
    assert guide.help_for("/help/tasks") is None


def test_the_help_pages_open(signed_in_client):
    client, _ = signed_in_client
    home = client.get("/help")
    assert home.status_code == 200
    assert "How do I" in home.text
    for section in guide.SECTIONS:
        page = client.get(f"/help/{section.slug}")
        assert page.status_code == 200, section.slug
        assert section.title.split()[0] in page.text
    assert client.get("/help/not-a-page").status_code == 404


def test_every_page_has_a_help_link(signed_in_client):
    client, _ = signed_in_client
    assert "Help for this page" in client.get("/candidates").text
    assert "Help &amp; guide" in client.get("/").text