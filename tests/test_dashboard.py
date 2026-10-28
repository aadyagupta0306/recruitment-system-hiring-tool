from datetime import datetime, timedelta

from sqlalchemy import select

from models import DuplicateFlag, Notification
from models.enums import SystemField
from services import dashboard
from services import notifications as notification_service
from services.clock import IST, now_utc
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round

S = SystemField


def test_working_days_skip_weekends():
    friday = datetime(2026, 10, 23, 10, 0, tzinfo=IST)
    monday = datetime(2026, 10, 26, 18, 0, tzinfo=IST)
    assert dashboard.working_days_since(friday, monday) == 1
    assert dashboard.working_days_since(friday, friday) == 0


def test_new_applications_count_toward_the_numbers(db_session):
    hiring_round, version = live_round(db_session)
    before = dashboard.build(db_session)
    submit(db_session, hiring_round, version)
    after = dashboard.build(db_session)

    assert after.new_this_week == before.new_this_week + 1
    assert after.awaiting_review == before.awaiting_review + 1
    assert after.emails_queued == before.emails_queued + 1


def test_old_applications_are_flagged_overdue(db_session):
    hiring_round, version = live_round(db_session)
    application = submit(db_session, hiring_round, version).application
    before = dashboard.build(db_session).overdue
    application.submitted_at = now_utc() - timedelta(days=30)
    db_session.flush()

    d = dashboard.build(db_session)
    assert d.overdue == before + 1
    assert any(w.application.id == application.id and w.overdue for w in d.waiting)


def test_duplicates_and_open_rounds_are_shown(db_session):
    hiring_round, version = live_round(db_session)
    before = dashboard.build(db_session).duplicates
    submit(db_session, hiring_round, version)
    submit(db_session, hiring_round, version, overrides={S.EMAIL: "same.phone@example.com"})

    d = dashboard.build(db_session)
    assert d.duplicates == before + 1
    summary = next(s for s in d.rounds if s.hiring_round.id == hiring_round.id)
    assert summary.total == 2
    assert ("Review", 2) in summary.stage_counts


def test_notifications_can_be_read_only_by_their_owner(db_session):
    founder = make_user(db_session)
    other = make_user(db_session, email="other@test.being")
    note = Notification(user=founder, kind="test", title="Test notification", link="/candidates")
    db_session.add(note)
    db_session.flush()

    assert notification_service.unread_count(db_session, founder) == 1
    assert notification_service.mark_read(db_session, note, other) is False
    assert notification_service.mark_read(db_session, note, founder) is True
    assert notification_service.unread_count(db_session, founder) == 0


def test_mark_all_as_read(db_session):
    founder = make_user(db_session)
    db_session.add_all([Notification(user=founder, kind="test", title=f"Test {i}") for i in range(3)])
    db_session.flush()
    notification_service.mark_all_read(db_session, founder)
    assert notification_service.unread_count(db_session, founder) == 0


def test_dashboard_page_shows_rounds_and_people(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    submit(db_session, hiring_round, version)
    page = client.get("/").text
    assert "Test Public Round" in page
    assert "Test Candidate" in page


def test_notification_badge_and_opening(signed_in_client, db_session):
    client, founder = signed_in_client
    note = Notification(user=founder, kind="test", title="Test open me", link="/candidates")
    db_session.add(note)
    db_session.flush()

    assert ">1<" in client.get("/notifications/count").text
    response = client.get(f"/notifications/{note.id}/open", follow_redirects=False)
    assert response.headers["location"] == "/candidates"
    db_session.expire_all()
    assert note.read_at is not None
    assert client.get("/notifications/count").text == ""