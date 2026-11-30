"""Demo copy only: sign in without Google so the screenshot robot can work. Never loaded on the real RMS."""
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from database.connection import get_db
from models import User

router = APIRouter()


@router.get("/demo-login")
def demo_login(request: Request, person: str = Query("", alias="as"), db: Session = Depends(get_db)):
    """/demo-login signs in as the Hiring Director; /demo-login?as=Aadya signs in as Aadya."""
    request.session.clear()
    request.session["login_email"] = config.ALLOWED_LOGIN_EMAIL
    query = select(User).where(User.full_name == person) if person else \
        select(User).where(User.is_hiring_director.is_(True))
    user = db.scalar(query.limit(1))
    if user is not None:
        request.session["user_id"] = user.id
    return RedirectResponse("/", status_code=303)