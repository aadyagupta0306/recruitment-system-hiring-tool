"""The candidate's private task page. No login: the random link is the key."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from database.connection import get_db
from models import StoredFile
from services import storage
from services import task_portal as portal
from services import tasks as task_service
from services.clock import now_utc
from templating import templates

router = APIRouter()

# Keep these pages out of search engines and browser caches, and never leak the link to other sites
PRIVATE = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
           "Cache-Control": "private, no-store"}


# ---------- Helpers ----------

def _get(db: Session, token: str):
    assignment = portal.find(db, token)
    if assignment is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return assignment


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _page(request: Request, db: Session, assignment, *, errors=None, values=None, ext_error=None,
          status_code=200):
    now = now_utc()
    application = assignment.application
    submission = assignment.submissions[-1] if assignment.submissions else None
    left, overdue = task_service.time_left(assignment.current_deadline, now)
    return templates.TemplateResponse(request, "public/task.html", {
        "a": assignment, "s": assignment.brief_snapshot or {}, "state": portal.state_of(assignment, now),
        "time_left": left, "overdue": overdue,
        "first_name": application.candidate.full_name.split()[0],
        "role_title": application.hiring_round.job_role.title,
        "submission": submission, "files": portal.files_for(db, submission) if submission else [],
        "errors": errors or {}, "values": values or {},
        "extension": assignment.extension,
        "can_request": portal.can_request_extension(assignment, now),
        "extension_options": portal.extension_options(assignment),
        "ext_error": ext_error,
    }, status_code=status_code, headers=PRIVATE)


# ---------- The page ----------

@router.get("/task/{token}", response_class=HTMLResponse)
def task_page(token: str, request: Request, db: Session = Depends(get_db)):
    return _page(request, db, _get(db, token))


@router.post("/task/{token}")
async def hand_in(token: str, request: Request, db: Session = Depends(get_db)):
    assignment = _get(db, token)
    form = await request.form()
    uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile) and f.filename]
    values = {"links": _text(form.get("links")), "note": _text(form.get("note"))}
    try:
        portal.submit_work(db, assignment, uploads=uploads, links_text=values["links"], note=values["note"])
    except portal.SubmissionClosed:
        return _page(request, db, assignment, status_code=409)
    except portal.SubmissionError as exc:
        return _page(request, db, assignment, errors=exc.errors, values=values, status_code=400)
    except storage.StorageError:
        db.rollback()
        return _page(request, db, assignment, values=values, status_code=502,
                     errors={"work": "Our file storage did not respond. Please try again in a minute."})
    db.commit()
    return RedirectResponse(f"/task/{token}", status_code=303)

@router.post("/task/{token}/extension")
async def ask_for_time(token: str, request: Request, db: Session = Depends(get_db)):
    assignment = _get(db, token)
    form = await request.form()
    hours, reason = _text(form.get("extra_hours")), _text(form.get("reason"))
    try:
        portal.request_extension(db, assignment, extra_hours=int(hours) if hours.isdigit() else 0, reason=reason)
    except portal.SubmissionClosed:
        return _page(request, db, assignment, status_code=409)
    except portal.ExtensionError as exc:
        return _page(request, db, assignment, ext_error=str(exc), status_code=400,
                     values={"extra_hours": hours, "reason": reason})
    db.commit()
    return RedirectResponse(f"/task/{token}", status_code=303)


@router.get("/task/{token}/brief")
def brief_pdf(token: str, db: Session = Depends(get_db)):
    """The brief's PDF, as it was when the task was sent."""
    assignment = _get(db, token)
    file_id = (assignment.brief_snapshot or {}).get("instructions_file_id")
    stored = db.get(StoredFile, file_id) if file_id else None
    if stored is None or portal.state_of(assignment, now_utc()) == portal.INACTIVE:
        raise HTTPException(status_code=404, detail="Brief not found")
    try:
        data = storage.get_store().get(stored.path)
    except storage.StorageError:
        raise HTTPException(status_code=502, detail="File storage is unavailable. Try again shortly.") from None
    return Response(content=data, media_type=stored.content_type, headers={
        **PRIVATE, "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(stored.original_filename)}",
    })