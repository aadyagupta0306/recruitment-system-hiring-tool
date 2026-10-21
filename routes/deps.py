from fastapi import Depends, Request
from sqlalchemy.orm import Session

import config
from database.connection import get_db
from models import User


class LoginRequired(Exception):
    """Nobody has signed in with Google yet."""


class PersonRequired(Exception):
    """Signed in, but no founder picked on 'Who's working?'."""


def is_signed_in(request: Request) -> bool:
    return request.session.get("login_email") == config.ALLOWED_LOGIN_EMAIL


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Use on every internal page. Returns the founder who is working."""
    if not is_signed_in(request):
        raise LoginRequired()
    user_id = request.session.get("user_id")
    user = db.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        request.session.pop("user_id", None)
        raise PersonRequired()
    return user