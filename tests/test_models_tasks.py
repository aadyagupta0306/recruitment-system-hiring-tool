from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from models import TaskAssignment, TaskBrief, TaskExtension, TaskSubmission
from models.enums import (
    ApplicationOutcome,
    ExtensionStatus,
    TaskBriefStatus,
    TaskRecommendation,
    TaskStatus,
)
from services.task_scoring import build_scorecard
from tests.factories import make_application, make_user


def test_full_task_cycle_keeps_history_and_never_changes_outcome(db_session):
    director = make_user(db_session)
    application = make_application(db_session)
    brief = TaskBrief(
        job_role=application.hiring_round.job_role,
        title="Instagram carousel",
        deliverables="A 5-slide carousel",
        status=TaskBriefStatus.APPROVED,
        approved_by=director,
    )
    now = datetime.now(timezone.utc)
    deadline = now + timedelta(hours=48)
    assignment = TaskAssignment(
        application=application,
        brief=brief,
        status=TaskStatus.SENT,
        sent_at=now,
        original_deadline=deadline,
        current_deadline=deadline,
        brief_snapshot={"title": brief.title, "deliverables": brief.deliverables},
    )
    db_session.add(assignment)
    db_session.flush()

    # Candidate asks for an extension, founder approves
    new_deadline = deadline + timedelta(hours=24)
    assignment.extension = TaskExtension(
        requested_deadline=new_deadline, status=ExtensionStatus.APPROVED, decided_by=director
    )
    assignment.current_deadline = new_deadline

    # Candidate submits
    assignment.submissions.append(TaskSubmission(links=["https://example.com/carousel"]))
    assignment.status = TaskStatus.SUBMITTED
    db_session.flush()

    # Founder scores it: (4+4+3+4+4) / 5 = 3.8
    scorecard = build_scorecard(
        assignment, director, understanding=4, creativity=4, execution=3, detail=4, instructions=4
    )
    db_session.add(scorecard)
    db_session.flush()

    assert assignment.original_deadline == deadline       # history kept
    assert assignment.current_deadline == new_deadline     # reminders follow this
    assert scorecard.average_score == Decimal("3.80")
    assert scorecard.recommendation == TaskRecommendation.PROGRESS
    assert application.outcome == ApplicationOutcome.ACTIVE  # score did NOT move the candidate
    assert len(assignment.submission_token) >= 16


def test_real_client_work_must_be_paid(db_session):
    application = make_application(db_session)
    db_session.add(TaskBrief(
        job_role=application.hiring_round.job_role,
        title="Client reel",
        deliverables="Edit a reel for a live client",
        involves_client_work=True,
        is_paid=False,
    ))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_skipping_a_task_requires_a_reason(db_session):
    application = make_application(db_session)
    db_session.add(TaskAssignment(application=application, status=TaskStatus.SKIPPED))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_skipping_with_a_reason_is_allowed(db_session):
    application = make_application(db_session)
    skip = TaskAssignment(
        application=application,
        status=TaskStatus.SKIPPED,
        skip_reason="Strong portfolio and trusted referral",
    )
    db_session.add(skip)
    db_session.flush()
    assert skip.id is not None


def test_only_one_extension_per_task(db_session):
    application = make_application(db_session)
    assignment = TaskAssignment(application=application, status=TaskStatus.SENT)
    db_session.add(assignment)
    db_session.flush()

    later = datetime.now(timezone.utc) + timedelta(days=3)
    db_session.add(TaskExtension(assignment_id=assignment.id, requested_deadline=later))
    db_session.flush()

    db_session.add(TaskExtension(assignment_id=assignment.id, requested_deadline=later))
    with pytest.raises(IntegrityError):
        db_session.flush()