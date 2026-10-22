import io
from datetime import timedelta

from starlette.datastructures import FormData, UploadFile

from models.enums import RecordStatus, SystemField
from services import apply as apply_service
from services import forms, lookups
from services import roles as role_service
from services import rounds as round_service
from services.clock import now_utc
from services.roles import RoleInput
from services.rounds import RoundInput
from tests.factories import make_user

S = SystemField


def live_round(db, founder=None):
    """An open role + open round with a published form."""
    founder = founder or make_user(db)
    lookups.ensure_defaults(db)
    role = role_service.create_role(db, RoleInput.from_form({
        "title": "Test Public Role", "employment_type": "intern", "default_task_policy": "required",
        "owner_id": str(founder.id), "portfolio_required": True}), actor=founder)
    role_service.change_status(db, role, RecordStatus.OPEN, actor=founder)
    hiring_round = round_service.create_round(
        db, role, RoundInput.from_form({"name": "Test Public Round", "closes_on": "2030-12-31"}), actor=founder)
    form = forms.create_form(db, hiring_round, actor=founder)
    version = forms.publish(db, forms.draft_version(form), actor=founder)
    round_service.change_status(db, hiring_round, RecordStatus.OPEN, actor=founder)
    return hiring_round, version


def question(version, key):
    return next(q for q in version.questions if q.system_key == key)


def text_answers(version, overrides=None):
    values = {
        S.FULL_NAME: "Test Candidate", S.EMAIL: "Test.Candidate@Example.com",
        S.PHONE: "+91 98765 43210", S.PORTFOLIO: "behance.net/testcandidate",
        S.EXPECTED_PAY: "Rs 12,000 per month",
        S.SOURCE_CHANNEL: question(version, S.SOURCE_CHANNEL).options[0]["value"],
        S.SOURCE_POST: question(version, S.SOURCE_POST).options[0]["value"],
    }
    values.update(overrides or {})
    return {f"q{question(version, key).id}": value for key, value in values.items()}


def upload(name="cv.pdf", content=b"%PDF-1.4 test"):
    return UploadFile(io.BytesIO(content), filename=name, size=len(content))


def form_data(version, cv=None, overrides=None):
    items = list(text_answers(version, overrides).items())
    items.append((f"q{question(version, S.RESUME).id}", cv if cv is not None else upload()))
    return FormData(items)


def check(version, data):
    return apply_service.validate_answers(forms.ordered_questions(version), data)


# ---------- Checking answers ----------

def test_valid_answers_pass_and_are_tidied(db_session):
    _, version = live_round(db_session)
    clean, errors = check(version, form_data(version))
    assert errors == {}
    assert clean[question(version, S.EMAIL).id] == "test.candidate@example.com"
    assert clean[question(version, S.PHONE).id] == "+919876543210"
    assert clean[question(version, S.PORTFOLIO).id] == "https://behance.net/testcandidate"


def test_every_required_question_is_checked(db_session):
    _, version = live_round(db_session)
    _, errors = check(version, FormData([]))
    assert len(errors) == 8  # all 8 required questions (portfolio is required for this role)


def test_bad_email_and_phone_are_refused(db_session):
    _, version = live_round(db_session)
    _, errors = check(version, form_data(version, overrides={S.EMAIL: "not-an-email", S.PHONE: "12345"}))
    assert question(version, S.EMAIL).id in errors
    assert question(version, S.PHONE).id in errors


def test_choices_must_come_from_the_list(db_session):
    _, version = live_round(db_session)
    _, errors = check(version, form_data(version, overrides={S.SOURCE_CHANNEL: "999999"}))
    assert question(version, S.SOURCE_CHANNEL).id in errors


def test_wrong_file_type_is_refused(db_session):
    _, version = live_round(db_session)
    _, errors = check(version, form_data(version, cv=upload("cv.exe")))
    assert ".pdf" in errors[question(version, S.RESUME).id]


def test_oversized_file_is_refused(db_session):
    _, version = live_round(db_session)
    big = upload(content=b"x" * (11 * 1024 * 1024))
    _, errors = check(version, form_data(version, cv=big))
    assert "under 10 MB" in errors[question(version, S.RESUME).id]


def test_round_stops_accepting_after_its_closing_date(db_session):
    hiring_round, _ = live_round(db_session)
    assert apply_service.availability(db_session, hiring_round)[0] is True
    hiring_round.closes_at = now_utc() - timedelta(days=1)
    accepting, reason, _ = apply_service.availability(db_session, hiring_round)
    assert (accepting, reason) == (False, "closed")


# ---------- The public pages ----------

def test_open_round_shows_the_form(public_client, db_session):
    hiring_round, _ = live_round(db_session)
    response = public_client.get(f"/apply/{hiring_round.public_token}")
    assert response.status_code == 200
    assert "Test Public Role at BEING." in response.text
    assert "Resume / CV" in response.text
    assert "Submit application" in response.text


def test_paused_round_is_not_accepting(public_client, db_session):
    hiring_round, _ = live_round(db_session)
    hiring_round.status = RecordStatus.PAUSED
    db_session.flush()
    response = public_client.get(f"/apply/{hiring_round.public_token}")
    assert "not accepting applications" in response.text
    assert "Submit application" not in response.text


def test_closed_round_says_when_it_closed(public_client, db_session):
    hiring_round, _ = live_round(db_session)
    hiring_round.closes_at = now_utc() - timedelta(days=1)
    db_session.flush()
    response = public_client.get(f"/apply/{hiring_round.public_token}")
    assert "closed on" in response.text


def test_unknown_link_is_not_found(public_client):
    assert public_client.get("/apply/not-a-real-link").status_code == 404


def test_submitting_with_missing_answers_shows_errors(public_client, db_session):
    hiring_round, _ = live_round(db_session)
    response = public_client.post(f"/apply/{hiring_round.public_token}", data={"consent": "on"})
    assert response.status_code == 400
    assert "This question is required." in response.text


def test_submitting_valid_answers_shows_the_thank_you_page(public_client, db_session):
    hiring_round, version = live_round(db_session)
    data = {**text_answers(version), "consent": "on"}
    files = {f"q{question(version, S.RESUME).id}": ("cv.pdf", b"%PDF-1.4 test", "application/pdf")}
    response = public_client.post(f"/apply/{hiring_round.public_token}", data=data, files=files)
    assert response.status_code == 200
    assert "Thanks, Test" in response.text


def test_founders_can_preview_the_form(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    response = client.get(f"/forms/{version.form.id}/preview")
    assert response.status_code == 200
    assert "Preview of v1" in response.text



def test_renamed_files_are_refused(db_session):
    _, version = live_round(db_session)
    fake = upload("cv.pdf", content=b"this is not really a pdf")
    _, errors = check(version, form_data(version, cv=fake))
    assert "does not look like a real .pdf" in errors[question(version, S.RESUME).id]



def test_closed_form_stops_applications(public_client, db_session):
    founder = make_user(db_session)
    hiring_round, version = live_round(db_session, founder=founder)
    forms.close_form(db_session, version.form, actor=founder)
    response = public_client.get(f"/apply/{hiring_round.public_token}")
    assert "no longer accepting applications" in response.text
    assert "Submit application" not in response.text


def test_visiting_after_the_deadline_closes_the_round(public_client, db_session):
    hiring_round, _ = live_round(db_session)
    hiring_round.closes_at = now_utc() - timedelta(minutes=1)
    db_session.flush()
    public_client.get(f"/apply/{hiring_round.public_token}")
    db_session.expire_all()
    assert hiring_round.status == RecordStatus.CLOSED