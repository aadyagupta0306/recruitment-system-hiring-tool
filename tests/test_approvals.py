import pytest
from sqlalchemy import select

from models import EmailMessage
from models.enums import EmailStatus
from services import approvals, briefs, mailer
from services import offers as offer_service
from services.mailer import MailError
from tests.factories import make_user
from tests.test_applications import submit
from tests.test_apply import live_round
from tests.test_offers import ready, terms
from tests.test_tasks import make_brief, setup


def held_email(db, application, n=1):
    email = EmailMessage(application=application, template_key="test_hold", to_email=application.candidate.email,
                         subject=f"Test: held email {n}", body="Test body", status=EmailStatus.AWAITING_APPROVAL,
                         requires_approval=True, idempotency_key=f"test_hold:{application.id}:{n}")
    db.add(email)
    db.flush()
    return email


def test_approving_one_email(db_session):
    founder, application, _ = setup(db_session)
    email = held_email(db_session, application)
    assert mailer.approve(db_session, [email], founder) == 1
    assert email.status == EmailStatus.APPROVED
    assert email.approved_by_id == founder.id


def test_approving_several_at_once_shares_a_batch(db_session):
    founder, application, _ = setup(db_session)
    first, second = held_email(db_session, application, 1), held_email(db_session, application, 2)
    mailer.approve(db_session, [first, second], founder)
    assert first.batch_id is not None
    assert first.batch_id == second.batch_id


def test_only_the_director_approves(db_session):
    _, application, _ = setup(db_session)
    email = held_email(db_session, application)
    other = make_user(db_session, email="other.founder@test.being")
    other.is_hiring_director = False
    with pytest.raises(MailError):
        mailer.approve(db_session, [email], other)


def test_editing_before_approving(db_session):
    founder, application, _ = setup(db_session)
    email = held_email(db_session, application)
    mailer.update_text(db_session, email, founder, "Test: better subject", "Test: kinder wording")
    assert email.subject == "Test: better subject"
    mailer.approve(db_session, [email], founder)
    with pytest.raises(MailError):  # approved emails can't be edited any more
        mailer.update_text(db_session, email, founder, "Test: again", "Test: again")


def test_everything_waiting_is_listed(db_session):
    founder, application = ready(db_session)
    email = held_email(db_session, application)
    offer = offer_service.select_candidate(db_session, application, founder)
    offer_service.save_terms(db_session, offer, founder, terms())
    offer_service.submit(db_session, offer, founder)
    brief = make_brief(db_session, founder, application.hiring_round.job_role, approve=False)
    briefs.submit_for_approval(db_session, brief, founder)

    lists = approvals.all_lists(db_session)
    assert email.id in {e.id for e in lists["emails"]}
    assert offer.id in {o.id for o in lists["offers"]}
    assert brief.id in {b.id for b in lists["briefs"]}
    assert approvals.total(db_session) >= 3


def test_the_approvals_pages(signed_in_client, db_session):
    client, founder = signed_in_client
    hiring_round, version = live_round(db_session, founder=founder)
    application = submit(db_session, hiring_round, version).application
    email = held_email(db_session, application)

    for key, _ in approvals.TABS:
        assert client.get(f"/approvals?tab={key}").status_code == 200
    assert client.get(f"/approvals/emails/{email.id}").status_code == 200
    assert client.get("/approvals/count").text != ""
    response = client.post("/approvals/emails/approve", data={"email_ids": [str(email.id)]}, follow_redirects=False)
    assert response.status_code == 303
    db_session.expire_all()
    assert email.status == EmailStatus.APPROVED