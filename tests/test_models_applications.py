import pytest
from sqlalchemy.exc import IntegrityError

from models import Answer, Application, ApplicationReview, Candidate, FormVersion, Question
from models.enums import ApplicationOutcome, FormVersionStatus, QuestionType
from tests.factories import make_published_form, make_round, make_user


def make_candidate(email="cand@test.being"):
    return Candidate(full_name="Test Candidate", email=email, phone="9000000001")


def test_old_applications_keep_their_form_version(db_session):
    hiring_round = make_round(db_session)
    form, v1 = make_published_form(db_session, hiring_round)

    application = Application(candidate=make_candidate(), hiring_round=hiring_round, form_version=v1)
    application.answers = [Answer(question=q, value=f"answer {q.position}") for q in v1.questions]
    db_session.add(application)
    db_session.flush()

    # HR edits the form: v1 is retired, v2 goes live with 3 questions
    v1.status = FormVersionStatus.SUPERSEDED
    db_session.flush()
    v2 = FormVersion(form=form, version_number=2, status=FormVersionStatus.PUBLISHED)
    v2.questions = [
        Question(position=i, question_type=QuestionType.SHORT_TEXT, label=f"Q{i}")
        for i in range(1, 4)
    ]
    db_session.add(v2)
    db_session.flush()

    assert application.form_version_id == v1.id
    assert {a.question.form_version_id for a in application.answers} == {v1.id}
    assert len(v2.questions) == 3


def test_only_one_published_version_per_form(db_session):
    hiring_round = make_round(db_session)
    form, _ = make_published_form(db_session, hiring_round)

    db_session.add(FormVersion(form=form, version_number=2, status=FormVersionStatus.PUBLISHED))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_candidate_can_apply_to_two_rounds_but_not_twice_to_one(db_session):
    round_1 = make_round(db_session, title="Graphic Designer")
    round_2 = make_round(db_session, title="Video Editor")
    _, form_1 = make_published_form(db_session, round_1)
    _, form_2 = make_published_form(db_session, round_2)
    candidate = make_candidate()

    app_1 = Application(candidate=candidate, hiring_round=round_1, form_version=form_1)
    app_2 = Application(candidate=candidate, hiring_round=round_2, form_version=form_2)
    db_session.add_all([app_1, app_2])
    db_session.flush()

    assert len(candidate.applications) == 2
    assert app_1.outcome == ApplicationOutcome.ACTIVE
    assert app_1.coordinated_on_whatsapp is False

    db_session.add(Application(candidate=candidate, hiring_round=round_1, form_version=form_1))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_review_scores_must_be_between_1_and_5(db_session):
    hiring_round = make_round(db_session)
    _, version = make_published_form(db_session, hiring_round)
    application = Application(candidate=make_candidate(), hiring_round=hiring_round, form_version=version)
    reviewer = make_user(db_session)
    db_session.add(application)
    db_session.flush()

    db_session.add(ApplicationReview(application=application, reviewer=reviewer, portfolio_score=6))
    with pytest.raises(IntegrityError):
        db_session.flush()