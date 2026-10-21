from fastapi.testclient import TestClient

from main import app
from models import User
from routes.deps import current_user

client = TestClient(app)


def test_health_check_is_public():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_dashboard_redirects_to_login_when_signed_out():
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_login_page_loads():
    response = client.get("/login")
    assert response.status_code == 200
    assert "Continue with Google" in response.text


def test_who_page_requires_google_sign_in():
    response = client.get("/who", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_dashboard_shows_the_founder_who_is_working():
    # Pretend Ishaan is signed in, without going through Google
    app.dependency_overrides[current_user] = lambda: User(
        id=1, full_name="Ishaan", is_hiring_director=True
    )
    try:
        response = client.get("/")
        assert response.status_code == 200
        assert "Ishaan" in response.text
        assert "Hiring Director" in response.text
        assert "Connected to database" in response.text
    finally:
        app.dependency_overrides.clear()