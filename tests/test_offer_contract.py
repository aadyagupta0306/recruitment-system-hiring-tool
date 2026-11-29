import base64
import io

import pytest
from sqlalchemy import select
from starlette.datastructures import UploadFile

from models import EmailMessage
from models.enums import ContractStatus
from services import mailer
from services import offers as offer_service
from services.offers import OfferValidationError
from tests.test_briefs import PDF_BYTES
from tests.test_offers import ready, terms


def pdf(name="contract.pdf", data=PDF_BYTES):
    return UploadFile(file=io.BytesIO(data), filename=name)


def offer_with_contract(db):
    founder, application = ready(db)
    offer = offer_service.select_candidate(db, application, founder)
    offer_service.save_terms(db, offer, founder, terms(), contract_pdf=pdf())
    offer_service.approve(db, offer, founder)
    return founder, application, offer


def offer_email(db, application):
    return db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                EmailMessage.template_key == "offer_letter"))


class CatchEmail:
    """Stands in for Gmail and keeps what was sent."""
    raw = None

    def send_raw(self, raw):
        self.raw = raw
        return "test-message-1"


def test_a_contract_pdf_can_be_attached(db_session):
    _, _, offer = offer_with_contract(db_session)
    assert offer.contract_file.original_filename == "contract.pdf"


def test_only_a_real_pdf_can_be_attached(db_session):
    founder, application = ready(db_session)
    offer = offer_service.select_candidate(db_session, application, founder)
    with pytest.raises(OfferValidationError) as caught:
        offer_service.save_terms(db_session, offer, founder, terms(), contract_pdf=pdf("contract.pdf", b"not a pdf"))
    assert "contract_pdf" in caught.value.errors


def test_the_contract_can_be_removed(db_session):
    founder, application = ready(db_session)
    offer = offer_service.select_candidate(db_session, application, founder)
    offer_service.save_terms(db_session, offer, founder, terms(), contract_pdf=pdf())
    offer_service.save_terms(db_session, offer, founder, terms(), remove_contract=True)
    assert offer.contract_file is None


def test_the_offer_email_carries_the_contract(db_session):
    founder, application, offer = offer_with_contract(db_session)
    offer_service.send(db_session, offer, founder)
    email = offer_email(db_session, application)
    assert email.attachment_file_ids == [offer.contract_file_id]
    assert "contract is attached" in email.body


def test_the_sent_email_includes_the_pdf(db_session):
    founder, application, offer = offer_with_contract(db_session)
    offer_service.send(db_session, offer, founder)
    catcher = CatchEmail()
    assert mailer.send_one(db_session, offer_email(db_session, application), catcher)
    sent = base64.urlsafe_b64decode(catcher.raw).decode(errors="ignore")
    assert 'filename="contract.pdf"' in sent


def test_accepting_marks_the_contract_as_sent(db_session):
    founder, _, offer = offer_with_contract(db_session)
    offer_service.send(db_session, offer, founder)
    offer_service.respond(db_session, offer, founder, accepted=True)
    assert offer.contract.status == ContractStatus.PENDING_SIGNATURE
    assert offer.contract.sent_for_signature_at is not None