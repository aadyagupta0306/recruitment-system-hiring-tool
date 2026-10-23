import io

from starlette.datastructures import UploadFile

from models.enums import ApplicationOutcome, SystemField
from services import forms, pipeline, storage
from services.forms import QuestionInput
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_forms_service import setup_form

S = SystemField


def _resume_file_id(application):
    answer = next(a for a in application.answers if a.question.system_key == S.RESUME)
    return answer.value["file_id"]


def _two_in_review(db, founder):
    hiring_round, version = live_round(db, founder=founder)
    first = submit(db, hiring_round, version).application
    second = submit(db, hiring_round, version, overrides={
        S.FULL_NAME: "Test Second Person", S.EMAIL: "second@example.com", S.PHONE: "+91 90000 00002"}).application
    return hiring_round, first, second


def test_pdf_is_shown_inside_the_app(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application

    response = client.get(f"/files/{_resume_file_id(application)}/view")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.content == b"%PDF-1.4 test"


def test_word_files_download_instead(signed_in_client, db_session):
    client, _ = signed_in_client
    upload = UploadFile(io.BytesIO(b"PK\x03\x04 test"), filename="cv.docx", size=10)
    stored = storage.save_upload(db_session, upload, folder="applications/test")
    response = client.get(f"/files/{stored.id}/view")
    assert response.headers["content-disposition"].startswith("attachment")


def test_application_page_has_a_view_cv_button(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application

    response = client.get(f"/applications/{application.id}")
    assert response.status_code == 200
    assert "View CV" in response.text
    assert f'data-file-url="/files/{_resume_file_id(application)}/view"' in response.text


def test_application_page_links_to_previous_and_next(signed_in_client, db_session):
    client, founder = signed_in_client
    _, first, second = _two_in_review(db_session, founder)

    assert pipeline.neighbours(db_session, first) == (None, second.id, 1, 2)
    page = client.get(f"/applications/{first.id}").text
    assert f'href="/applications/{second.id}"' in page
    assert "Review · 1 of 2" in page


def test_moving_takes_you_to_the_next_person(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, first, second = _two_in_review(db_session, founder)
    target = pipeline.ordered_stages(hiring_round)[1]

    response = client.post(f"/applications/{first.id}/move",
                           data={"stage_id": str(target.id), "view": "application"}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == f"/applications/{second.id}"
    assert "Next up in Review" in client.get(response.headers["location"]).text


def test_rejected_applications_page_through_the_rejected_group(db_session):
    from tests.factories import make_user
    _, first, second = _two_in_review(db_session, make_user(db_session))
    first.outcome = second.outcome = ApplicationOutcome.REJECTED
    db_session.flush()
    assert pipeline.neighbours(db_session, second) == (first.id, None, 2, 2)


def test_new_forms_accept_pdf_cvs_only(db_session):
    _, form = setup_form(db_session)
    resume = next(q for q in forms.draft_version(form).questions if q.system_key == S.RESUME)
    assert resume.settings["allowed_types"] == ["pdf"]


def test_cv_file_types_can_be_changed(db_session):
    founder, form = setup_form(db_session)
    resume = next(q for q in forms.draft_version(form).questions if q.system_key == S.RESUME)
    data = QuestionInput.from_form({"label": "Resume / CV", "max_size_mb": "5"}, ["pdf", "doc"],
                                   is_system=True, system_file=True)
    forms.update_question(db_session, resume, data, actor=founder)
    assert resume.settings == {"allowed_types": ["pdf", "doc"], "max_size_mb": 5}