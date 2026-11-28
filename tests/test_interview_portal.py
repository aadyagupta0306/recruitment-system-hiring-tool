from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from models import Notification
from models.enums import InterviewStatus, JobStatus, JobType
from services import interview_portal as portal
from services import interviews as interview_service
from services.clock import now_utc
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_interviews import form, in_ist, jobs
from tests.test_tasks import BASE, setup

FREE = "Test: any time after 4 PM on Friday works for me"


def offered(db):
    founder, application, _ = setup(db)
    return founder, interview_service.schedule(db, application, founder, form(founder), base_url=BASE)


def has_notification(db, founder, kind):
    return db.scalar(select(Notification).where(Notification.user_id == founder.id,
                                                Notification.kind == kind)) is not None


def test_the_page_shows_the_slots(public_client, db_session):
    _, interview = offered(db_session)
    page = public_client.get(f"/interview/{interview.booking_token}")
    assert page.status_code == 200
    assert "Confirm this time" in page.text
    assert public_client.get("/interview/not-a-real-token").status_code == 404


def test_booking_a_slot(public_client, db_session):
    founder, interview = offered(db_session)
    slot = interview.offered_slots[0]
    url = f"/interview/{interview.booking_token}"
    assert public_client.post(f"{url}/book", data={"slot": slot}, follow_redirects=False).status_code == 303

    db_session.expire_all()
    assert interview.status == InterviewStatus.SCHEDULED
    assert interview.scheduled_start == datetime.fromisoformat(slot)
    assert interview.scheduled_end - interview.scheduled_start == timedelta(minutes=30)
    pending = {j.job_type for j in jobs(db_session, interview) if j.status == JobStatus.PENDING}
    assert pending == {JobType.INTERVIEW_REMINDER_24H, JobType.INTERVIEW_REMINDER_1H}
    assert has_notification(db_session, founder, "interview_booked")
    assert "calendar.google.com" in public_client.get(url).text


def test_only_offered_future_slots_can_be_booked(db_session):
    _, interview = offered(db_session)
    with pytest.raises(portal.BookingError):
        portal.book_slot(db_session, interview, (now_utc() + timedelta(days=3)).isoformat(), base_url=BASE)
    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    with pytest.raises(portal.BookingError):  # already booked
        portal.book_slot(db_session, interview, interview.offered_slots[1], base_url=BASE)


def test_rescheduling_can_be_asked_once(db_session):
    founder, interview = offered(db_session)
    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    with pytest.raises(portal.BookingError):
        portal.request_reschedule(db_session, interview, "")
    portal.request_reschedule(db_session, interview, FREE)
    assert interview.reschedule_count == 1
    assert interview.reschedule_note == FREE
    assert has_notification(db_session, founder, "interview_reschedule_requested")
    with pytest.raises(portal.BookingError):
        portal.request_reschedule(db_session, interview, FREE)


def test_founder_can_change_the_time(db_session):
    founder, interview = offered(db_session)
    portal.book_slot(db_session, interview, interview.offered_slots[0], base_url=BASE)
    portal.request_reschedule(db_session, interview, FREE)
    interview_service.change_time(db_session, interview, founder, form(founder, mode="fixed", start=in_ist(72)),
                                  base_url=BASE)
    assert interview.status == InterviewStatus.SCHEDULED
    assert interview.reschedule_note is None
    assert len([j for j in jobs(db_session, interview) if j.status == JobStatus.PENDING]) == 2  # old ones cancelled


def test_a_cancelled_interview_page(public_client, db_session):
    founder, interview = offered(db_session)
    interview_service.cancel(db_session, interview, founder, "Test: role on hold")
    assert "no longer active" in public_client.get(f"/interview/{interview.booking_token}").text


def test_changing_the_time_from_the_pages(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    interview = interview_service.schedule(db_session, application, founder, form(founder), base_url=BASE)

    assert client.get(f"/interviews/{interview.id}/change").status_code == 200
    response = client.post(f"/interviews/{interview.id}/change", data={"mode": "fixed", "start": in_ist(30)},
                           follow_redirects=False)
    assert response.status_code == 303
    db_session.expire_all()
    assert interview.status == InterviewStatus.SCHEDULED