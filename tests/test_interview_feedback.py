from datetime import timedelta

import pytest
from sqlalchemy import select

from models import Notification
from models.enums import InterviewRecommendation, InterviewStatus, JobStatus
from services import interviews as interview_service
from services.clock import now_utc
from services.interviews import InterviewError
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_interviews import form, in_ist, jobs
from tests.test_tasks import BASE, setup


def panel_of_two(db):
    """An interview with the Hiring Director and one other founder on the panel."""
    founder, application, _ = setup(db)
    other = make_user(db, email="other.founder@test.being")
    other.is_hiring_director = False
    db.flush()
    interview = interview_service.schedule(
        db, application, founder,
        form(founder, mode="fixed", start=in_ist(48), panel=[str(founder.id), str(other.id)]), base_url=BASE)
    return founder, other, interview


def as_if_it_happened(db, interview):
    interview.scheduled_start = now_utc() - timedelta(hours=2)
    interview.scheduled_end = now_utc() - timedelta(hours=1)
    db.flush()


def notified(db, user, kind):
    return db.scalar(select(Notification).where(Notification.user_id == user.id, Notification.kind == kind)) is not None


def test_an_interview_cannot_be_marked_before_it_starts(db_session):
    founder, _, interview = panel_of_two(db_session)
    with pytest.raises(InterviewError):
        interview_service.mark_outcome(db_session, interview, founder, "completed")


def test_marking_completed_asks_the_panel_for_feedback(db_session):
    founder, other, interview = panel_of_two(db_session)
    as_if_it_happened(db_session, interview)
    interview_service.mark_outcome(db_session, interview, founder, "completed")
    assert interview.status == InterviewStatus.COMPLETED
    assert all(j.status == JobStatus.CANCELLED for j in jobs(db_session, interview))
    assert notified(db_session, other, "feedback_needed")


def test_who_can_give_feedback(db_session):
    founder, _, interview = panel_of_two(db_session)
    with pytest.raises(InterviewError):  # not completed yet
        interview_service.save_feedback(db_session, interview, founder, "hire", "")
    as_if_it_happened(db_session, interview)
    interview_service.mark_outcome(db_session, interview, founder, "completed")

    outsider = make_user(db_session, email="outsider@test.being")
    outsider.is_hiring_director = False
    with pytest.raises(InterviewError):
        interview_service.save_feedback(db_session, interview, outsider, "hire", "")
    with pytest.raises(InterviewError):
        interview_service.save_feedback(db_session, interview, founder, "maybe-ish", "")


def test_feedback_can_be_updated(db_session):
    founder, _, interview = panel_of_two(db_session)
    as_if_it_happened(db_session, interview)
    interview_service.mark_outcome(db_session, interview, founder, "completed")
    interview_service.save_feedback(db_session, interview, founder, "maybe", "Test: good but slow")
    interview_service.save_feedback(db_session, interview, founder, "hire", "Test: changed my mind")
    assert len(interview.feedback) == 1
    assert interview.feedback[0].recommendation == InterviewRecommendation.HIRE


def test_panel_members_see_others_only_after_giving_theirs(db_session):
    founder, other, interview = panel_of_two(db_session)
    as_if_it_happened(db_session, interview)
    interview_service.mark_outcome(db_session, interview, founder, "completed")
    interview_service.save_feedback(db_session, interview, founder, "hire", "Test: strong portfolio")

    view = interview_service.card(db_session, interview.application, other, base_url=BASE).feedback[interview.id]
    assert view.visible == []
    assert view.hidden == 1
    interview_service.save_feedback(db_session, interview, other, "maybe", "Test: needs guidance")
    view = interview_service.card(db_session, interview.application, other, base_url=BASE).feedback[interview.id]
    assert len(view.visible) == 2
    assert view.waiting_for == []


def test_all_feedback_in_tells_the_hiring_director(db_session):
    founder, other, interview = panel_of_two(db_session)
    as_if_it_happened(db_session, interview)
    interview_service.mark_outcome(db_session, interview, founder, "completed")
    interview_service.save_feedback(db_session, interview, founder, "hire", "")
    assert not notified(db_session, founder, "feedback_complete")
    interview_service.save_feedback(db_session, interview, other, "hire", "")
    assert notified(db_session, founder, "feedback_complete")


def test_a_no_show_can_be_given_another_time(db_session):
    founder, _, interview = panel_of_two(db_session)
    as_if_it_happened(db_session, interview)
    interview_service.mark_outcome(db_session, interview, founder, "no_show")
    assert interview.status == InterviewStatus.NO_SHOW
    interview_service.change_time(db_session, interview, founder, form(founder, mode="fixed", start=in_ist(30)),
                                  base_url=BASE)
    assert interview.status == InterviewStatus.SCHEDULED


def test_marking_and_feedback_from_the_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    interview = interview_service.schedule(db_session, application, founder,
                                           form(founder, mode="fixed", start=in_ist(48)), base_url=BASE)
    as_if_it_happened(db_session, interview)

    assert client.post(f"/interviews/{interview.id}/mark", data={"outcome": "completed"},
                       follow_redirects=False).status_code == 303
    assert client.post(f"/interviews/{interview.id}/feedback",
                       data={"recommendation": "hire", "notes": "Test: great walkthrough"},
                       follow_redirects=False).status_code == 303
    page = client.get(f"/applications/{application.id}").text
    assert "Test: great walkthrough" in page
    assert "1 Hire" in page