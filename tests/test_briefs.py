import io

import pytest
from sqlalchemy import select
from starlette.datastructures import UploadFile

from models import Notification, TaskBrief
from models.enums import TaskBriefStatus
from services import briefs, storage
from tests.factories import make_user
from tests.test_apply import live_round

PDF_BYTES = b"%PDF-1.4 test brief"


def pdf_upload(name="brief.pdf", data=PDF_BYTES):
    return UploadFile(file=io.BytesIO(data), filename=name)


def brief_form(db, founder, **overrides):
    hiring_round, _ = live_round(db, founder=founder)
    values = {"job_role_id": str(hiring_round.job_role.id), "title": "Test brief", "mode": "pdf",
              "deliverables": "Three test posts", "deadline_hours": "48"}
    values.update(overrides)
    return values


def writer(db):
    person = make_user(db, email="writer@test.being")
    person.is_hiring_director = False
    db.flush()
    return person


def test_a_written_brief_needs_the_brief_text(db_session):
    founder = make_user(db_session)
    data = briefs.BriefInput.from_form(brief_form(db_session, founder, mode="written"))
    with pytest.raises(briefs.BriefValidationError) as caught:
        briefs.create_brief(db_session, data, founder)
    assert "context" in caught.value.errors


def test_a_pdf_brief_needs_a_real_pdf(db_session):
    founder = make_user(db_session)
    data = briefs.BriefInput.from_form(brief_form(db_session, founder))
    with pytest.raises(briefs.BriefValidationError) as caught:
        briefs.create_brief(db_session, data, founder)
    assert "instructions_pdf" in caught.value.errors
    with pytest.raises(briefs.BriefValidationError):
        briefs.create_brief(db_session, data, founder, pdf=pdf_upload("brief.docx", b"PK\x03\x04 test"))
    with pytest.raises(briefs.BriefValidationError):
        briefs.create_brief(db_session, data, founder, pdf=pdf_upload("fake.pdf", b"not a pdf"))


def test_client_work_must_be_paid(db_session):
    founder = make_user(db_session)
    data = briefs.BriefInput.from_form(brief_form(db_session, founder, involves_client_work="on"))
    with pytest.raises(briefs.BriefValidationError) as caught:
        briefs.create_brief(db_session, data, founder, pdf=pdf_upload())
    assert "is_paid" in caught.value.errors


def test_pdf_brief_is_stored_as_a_draft(db_session):
    founder = make_user(db_session)
    data = briefs.BriefInput.from_form(
        brief_form(db_session, founder, reference_links="https://drive.google.com/test\n\n"))
    brief = briefs.create_brief(db_session, data, founder, pdf=pdf_upload())
    assert brief.status == TaskBriefStatus.DRAFT
    assert storage.get_store().get(brief.instructions_file.path) == PDF_BYTES
    assert brief.reference_links == ["https://drive.google.com/test"]


def test_approval_flow(db_session):
    founder = make_user(db_session)
    author = writer(db_session)
    data = briefs.BriefInput.from_form(brief_form(db_session, founder))
    brief = briefs.create_brief(db_session, data, author, pdf=pdf_upload())

    briefs.submit_for_approval(db_session, brief, author)
    assert brief.status == TaskBriefStatus.PENDING_APPROVAL
    assert db_session.scalar(select(Notification).where(
        Notification.user_id == founder.id, Notification.kind == "brief_approval")) is not None

    with pytest.raises(briefs.BriefError):
        briefs.approve(db_session, brief, author)  # not the Hiring Director
    briefs.approve(db_session, brief, founder)
    assert brief.status == TaskBriefStatus.APPROVED
    assert brief.approved_by_id == founder.id


def test_editing_an_approved_brief_needs_approval_again(db_session):
    founder = make_user(db_session)
    form = brief_form(db_session, founder)
    brief = briefs.create_brief(db_session, briefs.BriefInput.from_form(form), founder, pdf=pdf_upload())
    briefs.approve(db_session, brief, founder)

    lost = briefs.update_brief(db_session, brief, briefs.BriefInput.from_form({**form, "title": "Test brief v2"}), founder)
    assert lost is True
    assert brief.status == TaskBriefStatus.DRAFT
    assert brief.title == "Test brief v2"
    assert brief.instructions_file is not None  # no new file chosen, so the PDF stays


def test_create_and_approve_through_the_pages(signed_in_client, db_session):
    client, founder = signed_in_client
    form = brief_form(db_session, founder, title="Test page brief")
    response = client.post("/briefs/new", data=form, follow_redirects=False,
                           files={"instructions_pdf": ("brief.pdf", PDF_BYTES, "application/pdf")})
    assert response.status_code == 303
    brief_id = int(response.headers["location"].split("/")[2].split("?")[0])

    assert "Test page brief" in client.get(f"/briefs/{brief_id}").text
    assert client.post(f"/briefs/{brief_id}/approve", follow_redirects=False).status_code == 303
    db_session.expire_all()
    assert db_session.get(TaskBrief, brief_id).status == TaskBriefStatus.APPROVED
    assert "Test page brief" in client.get("/briefs").text


def test_form_errors_are_shown(signed_in_client, db_session):
    client, founder = signed_in_client
    response = client.post("/briefs/new", data=brief_form(db_session, founder, title=""))
    assert response.status_code == 400
    assert "Give the brief a title" in response.text