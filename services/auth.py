def is_allowed_login(email: str | None, email_verified: bool | None, allowed_email: str) -> bool:
    """Only the verified company account may sign in."""
    if not email or not email_verified:
        return False
    return email.strip().lower() == allowed_email