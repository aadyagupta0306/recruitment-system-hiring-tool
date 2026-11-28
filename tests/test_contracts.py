import io

import pytest
from sqlalchemy import select
from starlette.datastructures import UploadFile

from models import Notification
from models.enums import ContractStatus
from services import contracts as contract_service
from services import offers as offer_service
from services.contracts import ContractError
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_briefs import PDF_BYTES
from tests.test_offers import approved_offer, interviewed, ready


def pdf(name="signed.pdf", data=PDF_BYTES):
    return UploadFile(file=io.BytesIO(data), filename=name)


def hire(db, founder, application):
    offer = approved_offer(db, founder, application)
    offer_service.send(db, offer, founder)
    offer_service.respond(db, offer, founder, accepted=True)
    return contract_service.contract_for(db, application)


def hired(db):
    founder, application = ready(db)
    return founder, application, hire(db, founder, application)


def test_hiring_creates_a_contract_to_prepare(db_session):
    _, _, contract = hired(db_session)
    assert contract is not None
    assert contract.status == ContractStatus.NOT_PREPARED


def test_marking_sent_for_signature(db_session):
    founder, _, contract = hired(db_session)
    contract_service.mark_sent(db_session, contract, founder, "Test: sent via DocuSign")
    assert contract.status == ContractStatus.PENDING_SIGNATURE
    assert contract.sent_for_signature_at is not None
    assert contract.notes == "Test: sent via DocuSign"


def test_signing_needs_a_real_pdf(db_session):
    founder, application, contract = hired(db_session)
    with pytest.raises(ContractError):
        contract_service.mark_signed(db_session, contract, founder, pdf("signed.pdf", b"not a pdf"))
    contract_service.mark_signed(db_session, contract, founder, pdf())
    assert contract.status == ContractStatus.SIGNED
    assert contract.signed_at is not None
    assert contract.signed_file.application_id == application.id


def test_not_needed_and_undo(db_session):
    founder, _, contract = hired(db_session)
    with pytest.raises(ContractError):
        contract_service.not_needed(db_session, contract, founder, "")
    contract_service.not_needed(db_session, contract, founder, "Test: one-off freelance piece")
    assert contract.status == ContractStatus.NOT_APPLICABLE

    other = make_user(db_session, email="other.founder@test.being")
    other.is_hiring_director = False
    with pytest.raises(ContractError):
        contract_service.reopen(db_session, contract, other)
    contract_service.reopen(db_session, contract, founder)
    assert contract.status == ContractStatus.NOT_PREPARED


def test_only_the_director_or_role_owner_changes_it(db_session):
    _, _, contract = hired(db_session)
    other = make_user(db_session, email="other.founder@test.being")
    other.is_hiring_director = False
    with pytest.raises(ContractError):
        contract_service.mark_sent(db_session, contract, other)


def test_uploading_the_signed_contract_from_the_page(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    interviewed(db_session, founder, application)
    contract = hire(db_session, founder, application)

    response = client.post(f"/contracts/{contract.id}/signed", follow_redirects=False,
                           files={"file": ("signed.pdf", PDF_BYTES, "application/pdf")})
    assert response.status_code == 303
    db_session.expire_all()
    assert contract.status == ContractStatus.SIGNED
    assert "View signed contract" in client.get(f"/applications/{application.id}").text