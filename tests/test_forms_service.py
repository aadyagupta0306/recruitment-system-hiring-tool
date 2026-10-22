import pytest

from models.enums import FormVersionStatus, LookupCategory, QuestionType, SystemField
from services import forms, lookups
from services import roles as role_service
from services import rounds as round_service
from services.forms import FormError, QuestionInput, QuestionValidationError
from services.roles import RoleInput
from services.rounds import RoundInput
from tests.factories import make_user

S = SystemField


def setup_form(db, portfolio=True):
    founder = make_user(db)  # the factory user is the Hiring Director
    values = {"title": "Test Form Role", "employment_type": "intern",
              "default_task_policy": "required", "owner_id": str(founder.id)}
    if portfolio:
        values["portfolio_required"] = True
    role = role_service.create_role(db, RoleInput.from_form(values), actor=founder)
    hiring_round = round_service.create_round(db, role, RoundInput.from_form({"name": "Test Form Round"}), actor=founder)
    return founder, forms.create_form(db, hiring_round, actor=founder)


def keys(version):
    return [q.system_key for q in forms.ordered_questions(version)]


def by_key(version, key):
    return next(q for q in version.questions if q.system_key == key)


def custom(**overrides):
    values = {"question_type": "short_text", "label": "Test question", "is_required": "on"}
    values.update(overrides)
    return QuestionInput.from_form(values)


def test_new_form_starts_with_the_required_questions(db_session):
    _, form = setup_form(db_session)
    draft = forms.draft_version(form)
    assert draft.version_number == 1
    assert keys(draft) == [S.FULL_NAME, S.EMAIL, S.PHONE, S.RESUME, S.PORTFOLIO,
                           S.EXPECTED_PAY, S.SOURCE_CHANNEL, S.SOURCE_POST]
    assert by_key(draft, S.PORTFOLIO).is_required is True


def test_portfolio_is_optional_when_the_role_does_not_need_it(db_session):
    _, form = setup_form(db_session, portfolio=False)
    assert by_key(forms.draft_version(form), S.PORTFOLIO).is_required is False


def test_choice_questions_need_two_options():
    with pytest.raises(QuestionValidationError) as exc:
        QuestionInput.from_form({"question_type": "dropdown", "label": "Pick one", "options_text": "Only one"})
    assert "options_text" in exc.value.errors


def test_custom_question_is_added_at_the_end(db_session):
    founder, form = setup_form(db_session)
    draft = forms.draft_version(form)
    forms.add_question(db_session, draft, custom(label="Test favourite brand"), actor=founder)
    assert forms.ordered_questions(draft)[-1].label == "Test favourite brand"


def test_required_questions_cannot_be_removed_but_portfolio_can(db_session):
    founder, form = setup_form(db_session)
    draft = forms.draft_version(form)
    with pytest.raises(FormError):
        forms.remove_question(db_session, by_key(draft, S.EMAIL), actor=founder)
    forms.remove_question(db_session, by_key(draft, S.PORTFOLIO), actor=founder)
    assert S.PORTFOLIO not in keys(draft)


def test_required_questions_can_be_reworded_but_not_retyped(db_session):
    founder, form = setup_form(db_session)
    email = by_key(forms.draft_version(form), S.EMAIL)
    data = QuestionInput.from_form({"label": "Your best email", "question_type": "short_text"}, is_system=True)
    forms.update_question(db_session, email, data, actor=founder)
    assert email.label == "Your best email"
    assert email.question_type == QuestionType.EMAIL
    assert email.is_required is True


def test_publishing_freezes_the_source_options(db_session):
    founder, form = setup_form(db_session)
    lookups.ensure_defaults(db_session)
    version = forms.publish(db_session, forms.draft_version(form), actor=founder)

    assert version.status == FormVersionStatus.PUBLISHED
    labels = [o["label"] for o in by_key(version, S.SOURCE_CHANNEL).options]
    assert "Instagram" in labels
    assert forms.draft_version(form) is None


def test_only_the_hiring_director_can_publish(db_session):
    _, form = setup_form(db_session)
    lookups.ensure_defaults(db_session)
    other = make_user(db_session, email="other@test.being")
    other.is_hiring_director = False
    with pytest.raises(FormError):
        forms.publish(db_session, forms.draft_version(form), actor=other)


def test_editing_after_publishing_creates_a_new_version(db_session):
    founder, form = setup_form(db_session)
    lookups.ensure_defaults(db_session)
    v1 = forms.publish(db_session, forms.draft_version(form), actor=founder)

    with pytest.raises(FormError):
        forms.add_question(db_session, v1, custom(), actor=founder)

    v2 = forms.start_new_draft(db_session, form, actor=founder)
    forms.add_question(db_session, v2, custom(label="Test new question"), actor=founder)
    forms.publish(db_session, v2, actor=founder)

    assert v1.status == FormVersionStatus.SUPERSEDED
    assert len(v1.questions) == 8          # the old version is untouched
    assert len(v2.questions) == 9
    assert forms.published_version(form) is v2
    assert {q.id for q in v1.questions}.isdisjoint({q.id for q in v2.questions})


def test_publishing_is_blocked_when_a_source_list_is_empty(db_session):
    founder, form = setup_form(db_session)
    lookups.ensure_defaults(db_session)
    for option in lookups.list_options(db_session, LookupCategory.SOURCE_POST):
        option.is_active = False
    db_session.flush()
    with pytest.raises(FormError):
        forms.publish(db_session, forms.draft_version(form), actor=founder)


def test_a_draft_can_only_be_discarded_when_another_version_exists(db_session):
    founder, form = setup_form(db_session)
    lookups.ensure_defaults(db_session)
    with pytest.raises(FormError):
        forms.discard_draft(db_session, forms.draft_version(form), actor=founder)

    v1 = forms.publish(db_session, forms.draft_version(form), actor=founder)
    draft = forms.start_new_draft(db_session, form, actor=founder)
    forms.discard_draft(db_session, draft, actor=founder)

    assert forms.draft_version(form) is None
    assert forms.published_version(form) is v1



def test_live_form_can_be_closed_and_reopened(db_session):
    founder, form = setup_form(db_session)
    lookups.ensure_defaults(db_session)
    v1 = forms.publish(db_session, forms.draft_version(form), actor=founder)

    forms.close_form(db_session, form, actor=founder)
    assert v1.status == FormVersionStatus.CLOSED
    assert forms.published_version(form) is None
    assert forms.state_label(form) == "Closed (v1)"

    forms.reopen_form(db_session, form, actor=founder)
    assert v1.status == FormVersionStatus.PUBLISHED


def test_only_the_hiring_director_can_close_a_form(db_session):
    founder, form = setup_form(db_session)
    lookups.ensure_defaults(db_session)
    forms.publish(db_session, forms.draft_version(form), actor=founder)
    other = make_user(db_session, email="other@test.being")
    other.is_hiring_director = False
    with pytest.raises(FormError):
        forms.close_form(db_session, form, actor=other)