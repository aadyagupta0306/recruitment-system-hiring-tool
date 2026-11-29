from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import Application, TaskAssignment, TaskBrief, User
from routes.deps import current_user, flash, pop_flash
from services import task_board
from services import tasks as task_service
from services.tasks import TaskError
from templating import templates

router = APIRouter()


# ---------- Helpers ----------

def _get_application(db: Session, application_id: int) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _back(application_id: int) -> RedirectResponse:
    return RedirectResponse(f"/applications/{application_id}#trial-task", status_code=303)


# ---------- Send, skip, cancel ----------

@router.post("/applications/{application_id}/task/send")
def send_task(application_id: int, request: Request, brief_id: str = Form(""), deadline: str = Form(""),
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = _get_application(db, application_id)
    try:
        brief = db.get(TaskBrief, int(brief_id)) if brief_id.isdigit() else None
        if brief is None:
            raise TaskError("Choose a brief to send.")
        due = task_service.parse_deadline(deadline) if deadline.strip() else None
        task_service.send_task(db, application, brief, user, deadline=due, base_url=_base_url(request))
    except TaskError as exc:
        flash(request, str(exc), "error")
        return _back(application.id)
    db.commit()
    flash(request, f"Task sent to {application.candidate.full_name}. Copy the link below and share it until emails start in Phase 7.")
    return _back(application.id)


@router.post("/applications/{application_id}/task/skip")
def skip_task(application_id: int, request: Request, reason: str = Form(""),
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = _get_application(db, application_id)
    try:
        task_service.skip_task(db, application, user, reason)
    except TaskError as exc:
        flash(request, str(exc), "error")
        return _back(application.id)
    db.commit()
    flash(request, "Task skipped. Move them on to the next stage when you are ready.")
    return _back(application.id)


@router.post("/tasks/{assignment_id}/cancel")
def cancel_task(assignment_id: int, request: Request, reason: str = Form(""),
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    assignment = db.get(TaskAssignment, assignment_id)
    if assignment is None:
        raise HTTPException(status_code=404, detail="Task not found")
    try:
        task_service.cancel_task(db, assignment, user, reason)
    except TaskError as exc:
        flash(request, str(exc), "error")
        return _back(assignment.application_id)
    db.commit()
    flash(request, "Task cancelled. Its reminders and queued email were stopped.")
    return _back(assignment.application_id)

@router.post("/tasks/{assignment_id}/extension/{decision}")
@router.post("/tasks/{assignment_id}/extension/{decision}")
def decide_extension(assignment_id: int, decision: str, request: Request, back: str = Form(""),
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    assignment = db.get(TaskAssignment, assignment_id)
    if assignment is None or decision not in ("approve", "decline"):
        raise HTTPException(status_code=404, detail="Not found")

    def go_back():
        if back in ("/tasks?tab=extensions", "/approvals?tab=extensions"):  # only ever our own pages
            return RedirectResponse(back, status_code=303)
        return _back(assignment.application_id)

    try:
        if decision == "approve":
            task_service.approve_extension(db, assignment, user, base_url=_base_url(request))
        else:
            task_service.decline_extension(db, assignment, user, base_url=_base_url(request))
    except TaskError as exc:
        flash(request, str(exc), "error")
        return go_back()
    db.commit()
    flash(request, "Extension approved. The new deadline and its reminders are set." if decision == "approve"
          else "Extension declined. The original deadline stays.")
    return go_back()

# ---------- The Trial tasks page ----------

@router.get("/tasks", response_class=HTMLResponse)
def task_overview(request: Request, tab: str = "review",
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    if task_board.mark_missed(db):
        db.commit()
    lists = {
        "review": task_board.to_review(db),
        "waiting": task_board.waiting(db),
        "extensions": task_board.extension_requests(db),
        "missed": task_board.missed(db),
    }
    if tab not in lists:
        tab = "review"
    return templates.TemplateResponse(request, "tasks/list.html", {
        "user": user, "active": "tasks", "tab": tab, "tabs": task_board.TABS,
        "counts": {key: len(rows) for key, rows in lists.items()}, "rows": lists[tab],
        "message": pop_flash(request),
    })