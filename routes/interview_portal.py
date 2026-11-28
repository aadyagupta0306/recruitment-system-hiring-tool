"""The candidate's private interview page. No login: the random link is the key."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from services import interview_portal as portal
from services.clock import now_utc
from templating import templates

router = APIRouter()

PRIVATE = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
           "Cache-Control": "private, no-store"}
DONE = {
    "booked": "Your interview is booked! The meeting details have been sent to your email.",
    "asked": "Thanks, your request was sent. The team will get back to you with new times.",
}


# ---------- Helpers ----------

def _get(db: Session, token: str):
    interview = portal.find(db, token)
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview not found")
    return interview


def _page(request: Request, interview, *, done=None, error=None, values=None, status_code=200):
    now = now_utc()
    state = portal.state_of(interview, now)
    application = interview.application
    return templates.TemplateResponse(request, "public/interview.html", {
        "i": interview, "state": state, "slots": portal.open_slots(interview, now),
        "calendar": portal.calendar_link(interview) if state == portal.SCHEDULED else None,
        "can_reschedule": portal.can_reschedule(interview, now),
        "first_name": application.candidate.full_name.split()[0],
        "role_title": application.hiring_round.job_role.title,
        "message": DONE.get(done or ""), "error": error, "values": values or {},
    }, status_code=status_code, headers=PRIVATE)


# ---------- The page ----------

@router.get("/interview/{token}", response_class=HTMLResponse)
def interview_page(token: str, request: Request, done: str | None = None, db: Session = Depends(get_db)):
    return _page(request, _get(db, token), done=done)


@router.post("/interview/{token}/book")
def book(token: str, request: Request, slot: str = Form(""), db: Session = Depends(get_db)):
    interview = _get(db, token)
    try:
        portal.book_slot(db, interview, slot, base_url=str(request.base_url).rstrip("/"))
    except portal.BookingError as exc:
        return _page(request, interview, error=str(exc), status_code=409)
    db.commit()
    return RedirectResponse(f"/interview/{token}?done=booked", status_code=303)


@router.post("/interview/{token}/reschedule")
def reschedule(token: str, request: Request, message: str = Form(""), db: Session = Depends(get_db)):
    interview = _get(db, token)
    try:
        portal.request_reschedule(db, interview, message)
    except portal.BookingError as exc:
        return _page(request, interview, error=str(exc), values={"message": message}, status_code=400)
    db.commit()
    return RedirectResponse(f"/interview/{token}?done=asked", status_code=303)