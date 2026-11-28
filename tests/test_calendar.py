import pytest
from sqlalchemy import select

from models import EmailMessage, Notification
from models.enums import InterviewStatus
from services import google_calendar as calendar_service
from services import interview_portal as portal
from services import interviews as interview_service
from tests.test_interview_portal import offered
from tests.test_interviews import form, in_ist
from tests.test_tasks import BASE, setup


class FakeCalendar:
    """Stands in for Google Calendar in tests."""

    def __init__(self):
        self.events = {}
        self.fail = False

    def create_event(self, *, summary, description, start, end, attendee, meet, location=None):
        if self.fail:
            raise calendar_service.CalendarError("Test: Google is down")
        event_id = f"test-event-{len(self.events) + 1}"
        self.events[event_id] = {"start": start, "end": end, "attendee": attendee, "meet": meet}
        return event_id, "https://meet.google.com/test-meet" if meet else None

    def update_time(self, event_id, start, end):
        self.events[event_id].update(start=start, end=end)

    def update_details(self, event_id, *, description, location):
        pass

    def delete_event(self, event_id):
        self.events.pop(event_id, None)


@pytest.fixture
def fake_calendar():
    calendar = FakeCalendar()
    calendar_service.set_override(calendar)
    return calendar


def scheduled_emails(db, interview):
    return db.scalars(select(EmailMessage).where(EmailMessage.application_id == interview.application_id,
                                                 EmailMessage.template_key == "interview_scheduled")).all()


def test_booking_puts_the_interview_on_the_calendar(db_session, fake_calendar):
    _, interview = offered(db_session)
    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    event = fake_calendar.events[interview.calendar_event_id]
    assert event["attendee"] == interview.application.candidate.email
    assert event["start"] == interview.scheduled_start
    assert interview.meeting_link == "https://meet.google.com/test-meet"
    assert scheduled_emails(db_session, interview) == []  # Google sends the invite instead


def test_a_set_time_goes_on_the_calendar(db_session, fake_calendar):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(db_session, application, founder,
                                           form(founder, mode="fixed", start=in_ist(48)), base_url=BASE)
    assert interview.calendar_event_id in fake_calendar.events


def test_your_own_meeting_link_is_kept(db_session, fake_calendar):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(
        db_session, application, founder,
        form(founder, mode="fixed", start=in_ist(48), meeting_link="https://zoom.us/j/test"), base_url=BASE)
    assert interview.meeting_link == "https://zoom.us/j/test"
    assert fake_calendar.events[interview.calendar_event_id]["meet"] is False


def test_changing_the_time_moves_the_same_event(db_session, fake_calendar):
    founder, interview = offered(db_session)
    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    event_id = interview.calendar_event_id
    interview_service.change_time(db_session, interview, founder, form(founder, mode="fixed", start=in_ist(72)),
                                  base_url=BASE)
    assert interview.calendar_event_id == event_id
    assert fake_calendar.events[event_id]["start"] == interview.scheduled_start


def test_new_slots_or_cancelling_removes_the_event(db_session, fake_calendar):
    founder, interview = offered(db_session)
    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    interview_service.change_time(db_session, interview, founder, form(founder), base_url=BASE)  # new slots
    assert interview.calendar_event_id is None
    assert fake_calendar.events == {}

    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    interview_service.cancel(db_session, interview, founder, "Test: role on hold")
    assert fake_calendar.events == {}


def test_if_google_fails_the_booking_still_works(db_session, fake_calendar):
    fake_calendar.fail = True
    founder, interview = offered(db_session)
    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    assert interview.status == InterviewStatus.SCHEDULED
    assert interview.calendar_event_id is None
    assert len(scheduled_emails(db_session, interview)) == 1  # our own email as a fallback
    assert db_session.scalar(select(Notification).where(Notification.user_id == founder.id,
                                                        Notification.kind == "calendar_failed")) is not None


def test_calendar_keys_are_stored_encrypted():
    secret = calendar_service.encrypt("test-refresh-token")
    assert "test-refresh-token" not in secret
    assert calendar_service.decrypt(secret) == "test-refresh-token"


def test_the_calendar_settings_page(signed_in_client):
    client, _ = signed_in_client
    page = client.get("/settings/calendar")
    assert page.status_code == 200
    assert "Google Calendar" in page.text