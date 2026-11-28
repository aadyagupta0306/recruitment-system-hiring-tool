from datetime import timedelta

import pytest
from sqlalchemy import select

from models import EmailMessage, ScheduledJob
from models.enums import ApplicationOutcome, EmailStatus, InterviewStatus, JobStatus, JobType, StageType
from services import interviews as interview_service
from services.clock import IST, now_utc
from services.interviews import InterviewInput, InterviewValidationError
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_tasks import BASE, setup


def in_ist(hours):
    """A date-time box value `hours` from now."""
    return (now_utc() + timedelta(hours=hours)).astimezone(IST).strftime("%Y-%m-%dT%H:%M")


def form(founder, **overrides):
    values = {"round_number": "1", "mode": "slots", "panel": [str(founder.id)], "duration": "30",
              "slot": [in_ist(26), in_ist(50)], "start": "", "title": "", "meeting_link": "", "instructions": ""}
    values.update(overrides)
    return InterviewInput.from_form(values)


def emails(db, application, key):
    return db.scalars(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                 EmailMessage.template_key == key)).all()


def jobs(db, interview):
    return db.scalars(select(ScheduledJob).where(ScheduledJob.target_type == "interview",
                                                 ScheduledJob.target_id == interview.id)).all()


def test_offering_slots(db_session):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(db_session, application, founder, form(founder), base_url=BASE)
    assert interview.status == InterviewStatus.AWAITING_BOOKING
    assert len(interview.offered_slots) == 2
    assert [p.user_id for p in interview.participants] == [founder.id]
    assert application.current_stage.stage_type == StageType.INTERVIEW
    invite = emails(db_session, application, "interview_invitation")
    assert len(invite) == 1
    assert f"{BASE}/interview/{interview.booking_token}" in invite[0].body


def test_setting_the_time(db_session):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(db_session, application, founder,
                                           form(founder, mode="fixed", start=in_ist(48), duration="45"), base_url=BASE)
    assert interview.status == InterviewStatus.SCHEDULED
    assert interview.scheduled_end - interview.scheduled_start == timedelta(minutes=45)
    assert {j.job_type for j in jobs(db_session, interview)} == {JobType.INTERVIEW_REMINDER_24H, JobType.INTERVIEW_REMINDER_1H}
    assert len(emails(db_session, application, "interview_scheduled")) == 1


def test_bad_forms_are_refused(db_session):
    founder, application, _ = setup(db_session)
    for bad, field in [(form(founder, slot=[in_ist(26)]), "slots"),
                       (form(founder, slot=[in_ist(-2), in_ist(30)]), "slots"),
                       (form(founder, panel=[]), "panel"),
                       (form(founder, mode="fixed", start=""), "start"),
                       (form(founder, meeting_link="meet.google.com/abc"), "meeting_link")]:
        with pytest.raises(InterviewValidationError) as caught:
            interview_service.schedule(db_session, application, founder, bad, base_url=BASE)
        assert field in caught.value.errors


def test_round_two_waits_for_round_one(db_session):
    founder, application, _ = setup(db_session)
    application.hiring_round.interview_rounds = 2
    first = interview_service.schedule(db_session, application, founder, form(founder), base_url=BASE)
    with pytest.raises(InterviewValidationError):
        interview_service.schedule(db_session, application, founder, form(founder, round_number="2"), base_url=BASE)
    first.status = InterviewStatus.COMPLETED
    db_session.flush()
    second = interview_service.schedule(db_session, application, founder, form(founder, round_number="2"), base_url=BASE)
    assert second.round_number == 2


def test_cancelling_stops_reminders_and_emails(db_session):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(db_session, application, founder,
                                           form(founder, mode="fixed", start=in_ist(48)), base_url=BASE)
    interview_service.cancel(db_session, interview, founder, "Test: candidate asked to move it")
    assert interview.status == InterviewStatus.CANCELLED
    assert all(j.status == JobStatus.CANCELLED for j in jobs(db_session, interview))
    assert all(e.status == EmailStatus.CANCELLED for e in emails(db_session, application, "interview_scheduled"))
    again = interview_service.schedule(db_session, application, founder, form(founder), base_url=BASE)
    assert again.round_number == 1


def test_only_active_applicants(db_session):
    founder, application, _ = setup(db_session)
    application.outcome = ApplicationOutcome.ON_HOLD
    with pytest.raises(InterviewValidationError):
        interview_service.schedule(db_session, application, founder, form(founder), base_url=BASE)


def test_meeting_link_must_be_https(db_session):
    founder, application, _ = setup(db_session)
    interview = interview_service.schedule(db_session, application, founder, form(founder), base_url=BASE)
    with pytest.raises(interview_service.InterviewError):
        interview_service.set_meeting_link(db_session, interview, founder, "http://meet.google.com/abc")
    interview_service.set_meeting_link(db_session, interview, founder, "https://meet.google.com/test-abc")
    assert interview.meeting_link == "https://meet.google.com/test-abc"


def test_setting_up_from_the_pages(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application

    assert client.get(f"/applications/{application.id}/interviews/new").status_code == 200
    response = client.post(f"/applications/{application.id}/interviews/new", follow_redirects=False,
                           data={"round_number": "1", "mode": "slots", "panel": [str(founder.id)],
                                 "duration": "30", "slot": [in_ist(26), in_ist(50)]})
    assert response.status_code == 303
    page = client.get(f"/applications/{application.id}").text
    assert "Waiting for a slot" in page
    assert "/interview/" in page