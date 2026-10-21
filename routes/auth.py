from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from database.connection import get_db
from models import User
from routes.deps import is_signed_in
from services.auth import is_allowed_login
from templating import templates

router = APIRouter()

oauth = OAuth()
oauth.register(
    name="google",
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_id=config.GOOGLE_CLIENT_ID,
    client_secret=config.GOOGLE_CLIENT_SECRET,
    client_kwargs={"scope": "openid email profile"},
)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, error: str | None = None):
    if is_signed_in(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": error})


@router.get("/auth/google")
async def login_with_google(request: Request):
    """Sends the browser to Google's sign-in page."""
    redirect_uri = str(request.url_for("auth_callback"))
    return await oauth.google.authorize_redirect(request, redirect_uri, prompt="select_account")


@router.get("/auth/callback", name="auth_callback")
async def auth_callback(request: Request):
    """Google sends the browser back here after sign-in."""
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError:
        return RedirectResponse("/login?error=failed", status_code=303)

    info = token.get("userinfo") or {}
    request.session.clear()
    if not is_allowed_login(info.get("email"), info.get("email_verified"), config.ALLOWED_LOGIN_EMAIL):
        return RedirectResponse("/login?error=not_allowed", status_code=303)

    request.session["login_email"] = info["email"].strip().lower()
    return RedirectResponse("/who", status_code=303)


@router.get("/who", response_class=HTMLResponse)
def who_page(request: Request, db: Session = Depends(get_db)):
    if not is_signed_in(request):
        return RedirectResponse("/login", status_code=303)
    founders = db.scalars(
        select(User).where(User.is_active.is_(True)).order_by(User.full_name)
    ).all()
    return templates.TemplateResponse(request, "who.html", {"founders": founders})


@router.post("/who")
def pick_person(request: Request, user_id: int = Form(...), db: Session = Depends(get_db)):
    if not is_signed_in(request):
        return RedirectResponse("/login", status_code=303)
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return RedirectResponse("/who", status_code=303)
    request.session["user_id"] = user.id
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)