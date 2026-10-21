from services.auth import is_allowed_login

ALLOWED = "info@beingcompany.in"


def test_company_account_is_allowed_regardless_of_capitals():
    assert is_allowed_login("Info@BeingCompany.in", True, ALLOWED)


def test_other_accounts_are_refused():
    assert not is_allowed_login("someone@gmail.com", True, ALLOWED)


def test_unverified_email_is_refused():
    assert not is_allowed_login("info@beingcompany.in", False, ALLOWED)


def test_missing_email_is_refused():
    assert not is_allowed_login(None, True, ALLOWED)