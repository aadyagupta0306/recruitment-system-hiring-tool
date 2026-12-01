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

def test_every_screenshot_in_the_guide_exists():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    missing = []
    for page in (root / "templates" / "guide").glob("*.html"):
        for name in re.findall(r'g\.step\(\d+,\s*"[^"]*",\s*"([^"]+)"', page.read_text(encoding="utf-8")):
            if not (root / "static" / "guide" / f"{name}.png").exists():
                missing.append(f"{page.name}: {name}")
    assert not missing, f"Screenshots missing (run scripts/screenshots.py): {missing}"