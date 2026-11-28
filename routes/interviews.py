from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.connection import get_db
from models import Application, Interview, User
from models.enums import ApplicationOutcome
from routes.deps import current_user, flash
from services import interviews as interview_service
from services.interviews import InterviewError, InterviewInput, InterviewValidationError
from services import interview_board
from templating import templates


router = APIRouter()


# ---------- Helpers ----------

def _get_application(db: Session, application_id: int) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


def _get_interview(db: Session, interview_id: int) -> Interview:
    interview = db.get(Interview, interview_id)
    if interview is None:
        raise HTTPException(status_code=404, detail="Interview not found")
    return interview


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _back(application_id: int) -> RedirectResponse:
    return RedirectResponse(f"/applications/{application_id}#interviews", status_code=303)


def _form_page(request: Request, db: Session, user: User, application: Application, data: InterviewInput,
               errors: dict | None = None, status_code: int = 200):
    people = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.full_name)).all()
    return templates.TemplateResponse(request, "interviews/new.html", {
        "user": user, "active": "candidates", "application": application, "data": data,
        "errors": errors or {}, "people": people, "durations": interview_service.DURATIONS,
        "max_slots": interview_service.MAX_SLOTS,
    }, status_code=status_code)


# ---------- Set up an interview ----------

@router.get("/applications/{application_id}/interviews/new", response_class=HTMLResponse)
def new_interview(application_id: int, request: Request,
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = _get_application(db, application_id)
    number = interview_service.next_round_number(interview_service.interviews_for(db, application),
                                                 interview_service.rounds_for(application.hiring_round))
    if number is None or application.outcome != ApplicationOutcome.ACTIVE:
        flash(request, "An interview cannot be set up for this application right now.", "error")
        return _back(application.id)
    return _form_page(request, db, user, application, InterviewInput(round_number=number, panel_ids=[user.id]))


@router.post("/applications/{application_id}/interviews/new")
async def create_interview(application_id: int, request: Request,
                           db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = _get_application(db, application_id)
    data = InterviewInput.from_form(await request.form())
    try:
        interview = interview_service.schedule(db, application, user, data, base_url=_base_url(request))
    except InterviewValidationError as exc:
        return _form_page(request, db, user, application, data, exc.errors, status_code=400)
    db.commit()
    if interview.status.value == "scheduled":
        flash(request, f"{interview.title} scheduled. Share the link below until emails start in Phase 7.")
    else:
        flash(request, f"{interview.title} set up. Share the link below so they can pick a slot.")
    return _back(application.id)


# ---------- Cancel and meeting link ----------

@router.post("/interviews/{interview_id}/cancel")
def cancel_interview(interview_id: int, request: Request, reason: str = Form(""),
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    interview = _get_interview(db, interview_id)
    try:
        interview_service.cancel(db, interview, user, reason)
    except InterviewError as exc:
        flash(request, str(exc), "error")
        return _back(interview.application_id)
    db.commit()
    flash(request, "Interview cancelled. Its reminders and unsent emails were stopped. Let the candidate know.")
    return _back(interview.application_id)


@router.post("/interviews/{interview_id}/meeting-link")
def save_meeting_link(interview_id: int, request: Request, meeting_link: str = Form(""),
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    interview = _get_interview(db, interview_id)
    try:
        interview_service.set_meeting_link(db, interview, user, meeting_link)
    except InterviewError as exc:
        flash(request, str(exc), "error")
        return _back(interview.application_id)
    db.commit()
    flash(request, "Meeting link saved. It shows on the candidate's interview page.")
    return _back(interview.application_id)

# ---------- Change the time ----------

def _change_page(request: Request, user: User, interview: Interview, data: InterviewInput,
                 errors: dict | None = None, status_code: int = 200):
    return templates.TemplateResponse(request, "interviews/change.html", {
        "user": user, "active": "candidates", "interview": interview, "application": interview.application,
        "data": data, "errors": errors or {}, "max_slots": interview_service.MAX_SLOTS,
    }, status_code=status_code)


@router.get("/interviews/{interview_id}/change", response_class=HTMLResponse)
def change_interview(interview_id: int, request: Request,
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    interview = _get_interview(db, interview_id)
    if interview.status not in interview_service.CHANGEABLE:
        flash(request, "This interview can no longer be changed.", "error")
        return _back(interview.application_id)
    return _change_page(request, user, interview, InterviewInput(round_number=interview.round_number))


@router.post("/interviews/{interview_id}/change")
async def save_interview_time(interview_id: int, request: Request,
                              db: Session = Depends(get_db), user: User = Depends(current_user)):
    interview = _get_interview(db, interview_id)
    data = InterviewInput.from_form(await request.form())
    try:
        interview_service.change_time(db, interview, user, data, base_url=_base_url(request))
    except InterviewValidationError as exc:
        return _change_page(request, user, interview, data, exc.errors, status_code=400)
    except InterviewError as exc:
        flash(request, str(exc), "error")
        return _back(interview.application_id)
    db.commit()
    flash(request, "Interview time updated. Share the link again so the candidate sees the change.")
    return _back(interview.application_id)

# ---------- After the interview ----------

@router.post("/interviews/{interview_id}/mark")
def mark_interview(interview_id: int, request: Request, outcome: str = Form(""),
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    interview = _get_interview(db, interview_id)
    try:
        interview_service.mark_outcome(db, interview, user, outcome)
    except InterviewError as exc:
        flash(request, str(exc), "error")
        return _back(interview.application_id)
    db.commit()
    flash(request, "Marked completed. The panel has been asked for feedback." if outcome == "completed"
          else "Marked as a no-show. Give them another time, or make a decision.")
    return _back(interview.application_id)


@router.post("/interviews/{interview_id}/feedback")
def save_feedback(interview_id: int, request: Request, recommendation: str = Form(""), notes: str = Form(""),
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    interview = _get_interview(db, interview_id)
    try:
        interview_service.save_feedback(db, interview, user, recommendation, notes)
    except InterviewError as exc:
        flash(request, str(exc), "error")
        return _back(interview.application_id)
    db.commit()
    flash(request, "Feedback saved.")
    return _back(interview.application_id)

# ---------- The Interviews page ----------

@router.get("/interviews", response_class=HTMLResponse)
def interview_overview(request: Request, tab: str = "upcoming", mine: str = "",
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    lists = interview_board.all_lists(db, user)
    if tab not in lists:
        tab = "upcoming"
    only_mine = mine == "1" and tab in interview_board.INTERVIEW_TABS
    rows = [r for r in lists[tab] if r.mine] if only_mine else lists[tab]
    return templates.TemplateResponse(request, "interviews/list.html", {
        "user": user, "active": "interviews", "tab": tab, "tabs": interview_board.TABS,
        "counts": {key: len(items) for key, items in lists.items()}, "rows": rows,
        "only_mine": only_mine, "interview_tab": tab in interview_board.INTERVIEW_TABS,
    })