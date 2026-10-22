import io

from starlette.datastructures import UploadFile

from models import StoredFile
from services import storage


def pdf_upload(name="My CV (final).PDF", content=b"%PDF-1.4 test"):
    return UploadFile(io.BytesIO(content), filename=name, size=len(content))


def test_file_contents_must_match_the_extension():
    assert storage.looks_like("pdf", b"%PDF-1.7")
    assert not storage.looks_like("pdf", b"MZ\x90\x00")  # a Windows program, not a PDF


def test_storage_names_are_safe():
    assert storage.safe_name("My CV (final).PDF") == "my-cv-final.pdf"
    tricky = storage.safe_name("../../etc/passwd")
    assert "/" not in tricky and ".." not in tricky


def test_saving_an_upload_stores_the_file_and_records_it(db_session, memory_storage):
    stored = storage.save_upload(db_session, pdf_upload(), folder="applications/test")

    assert stored.id is not None
    assert stored.path.startswith("applications/test/")
    assert stored.path.endswith("/my-cv-final.pdf")
    assert stored.original_filename == "My CV (final).PDF"
    assert stored.content_type == "application/pdf"
    assert memory_storage.files[stored.path][0] == b"%PDF-1.4 test"


def test_founders_get_a_temporary_link(signed_in_client, db_session):
    client, _ = signed_in_client
    stored = storage.save_upload(db_session, pdf_upload(), folder="applications/test")
    response = client.get(f"/files/{stored.id}", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("memory://")


def test_files_need_a_signed_in_founder(public_client, db_session):
    stored = storage.save_upload(db_session, pdf_upload(), folder="applications/test")
    response = public_client.get(f"/files/{stored.id}", follow_redirects=False)
    assert response.headers["location"] == "/login"