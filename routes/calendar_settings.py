"""Settings → Google Calendar: connect info@ once, check it, or disconnect."""
import secrets

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import User
from routes.deps import current_user, flash, pop_flash
from services import google_calendar as calendar_service
from templating import templates

router = APIRouter(prefix="/settings/calendar")


# ---------- Helpers ----------

def _back() -> RedirectResponse:
    return RedirectResponse("/settings/calendar", status_code=303)


def _not_director(request: Request, user: User) -> RedirectResponse | None:
    if user.is_hiring_director:
        return None
    flash(request, "Only the Hiring Director can change the calendar connection.", "error")
    return _back()


# ---------- Pages ----------

@router.get("", response_class=HTMLResponse)
def calendar_page(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return templates.TemplateResponse(request, "settings/calendar.html", {
        "user": user, "active": "settings", "conn": calendar_service.connection(db),
        "message": pop_flash(request),
    })


@router.get("/connect")
def connect(request: Request, user: User = Depends(current_user)):
    if (blocked := _not_director(request, user)) is not None:
        return blocked
    state = secrets.token_urlsafe(24)
    request.session["calendar_state"] = state
    redirect_uri = str(request.url_for("calendar_callback"))
    return RedirectResponse(calendar_service.auth_url(redirect_uri, state), status_code=303)


@router.get("/callback", name="calendar_callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "",
             db: Session = Depends(get_db), user: User = Depends(current_user)):
    if (blocked := _not_director(request, user)) is not None:
        return blocked
    expected = request.session.pop("calendar_state", None)
    if error or not code or not expected or not secrets.compare_digest(state, expected):
        flash(request, "The calendar was not connected. Please try again.", "error")
        return _back()
    try:
        conn = calendar_service.finish_connect(db, code=code, redirect_uri=str(request.url_for("calendar_callback")),
                                               actor=user)
    except calendar_service.CalendarError as exc:
        flash(request, str(exc), "error")
        return _back()
    db.commit()
    flash(request, f"Connected to {conn.account_email}. Interviews will now go on this calendar with a Meet link.")
    return _back()


@router.post("/test")
def test_connection(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    try:
        calendar_service.check_connection(db)
    except calendar_service.CalendarError as exc:
        calendar_service.record_error(db, str(exc))
        db.commit()
        flash(request, f"The check failed: {exc}", "error")
        return _back()
    flash(request, "All good. The RMS created and deleted a test event on the calendar.")
    return _back()


@router.post("/disconnect")
def disconnect(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if (blocked := _not_director(request, user)) is not None:
        return blocked
    calendar_service.disconnect(db, user)
    db.commit()
    flash(request, "Calendar disconnected. Interviews will now use the RMS emails and manual Meet links.")
    return _back()