from itertools import groupby

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from database.connection import get_db
from models import JobRole, TaskBrief, User
from models.enums import RecordStatus, TaskBriefStatus
from routes.deps import current_user, flash
from services import briefs
from services.storage import StorageError
from templating import templates

router = APIRouter(prefix="/briefs")

DONE_MESSAGES = {
    "created": "Brief saved as a draft.",
    "updated": "Changes saved.",
    "reapproval": "Changes saved. This brief was approved before, so it needs approving again.",
    "submitted": "Sent to the Hiring Director for approval.",
    "approved": "Approved. This brief can now be sent to candidates.",
    "sent_back": "Sent back to the author as a draft.",
    "archived": "Archived. It will no longer be offered when sending tasks.",
    "restored": "Restored as a draft. It needs approving before it can be used.",
}

FILTERS = [("", "Active"), ("pending_approval", "Waiting for approval"), ("approved", "Approved"),
           ("draft", "Drafts"), ("archived", "Archived")]

STORAGE_DOWN = {"instructions_pdf": "File storage is unavailable right now. Try again in a minute."}


# ---------- Helpers (kept above the routes) ----------

def _get_brief(db: Session, brief_id: int) -> TaskBrief:
    brief = db.get(TaskBrief, brief_id)
    if brief is None:
        raise HTTPException(status_code=404, detail="Brief not found")
    return brief


def _upload(form, name: str):
    """The chosen file, or None if the founder didn't choose one."""
    value = form.get(name)
    return value if isinstance(value, UploadFile) and value.filename else None


def _plain(form) -> dict:
    """The text fields of a submitted form, to refill it after an error."""
    return {key: value for key, value in form.items() if isinstance(value, str)}


def _values_from(brief: TaskBrief) -> dict:
    return {
        "job_role_id": str(brief.job_role_id), "title": brief.title,
        "mode": briefs.PDF if brief.instructions_file_id else briefs.WRITTEN,
        "deliverables": brief.deliverables or "", "context": brief.context or "",
        "format_specs": brief.format_specs or "", "evaluation_criteria": brief.evaluation_criteria or "",
        "submission_instructions": brief.submission_instructions or "",
        "deadline_hours": str(brief.default_deadline_hours),
        "is_paid": "on" if brief.is_paid else "", "payment_amount": str(brief.payment_amount or ""),
        "payment_note": brief.payment_note or "",
        "involves_client_work": "on" if brief.involves_client_work else "",
        "contact_user_id": str(brief.contact_user_id or ""),
        "reference_links": "\n".join(brief.reference_links or []),
    }


def _form_page(request: Request, db: Session, user: User, *, values: dict, brief: TaskBrief | None = None,
               errors: dict | None = None, status_code: int = 200):
    roles = db.scalars(select(JobRole).where(JobRole.status != RecordStatus.ARCHIVED).order_by(JobRole.title)).all()
    people = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.full_name)).all()
    return templates.TemplateResponse(request, "briefs/form.html", {
        "user": user, "active": "tasks", "brief": brief, "values": values, "errors": errors or {},
        "roles": roles, "people": people,
    }, status_code=status_code)


def _detail_page(request: Request, user: User, brief: TaskBrief, *, done: str | None = None,
                 error: str | None = None, status_code: int = 200):
    return templates.TemplateResponse(request, "briefs/detail.html", {
        "user": user, "active": "tasks", "brief": brief, "error": error,
        "done": DONE_MESSAGES.get(done or ""), "labels": briefs.STATUS_LABELS, "time_label": briefs.time_label,
    }, status_code=status_code)


ACTIONS = {
    "submit": (briefs.submit_for_approval, "submitted"),
    "approve": (briefs.approve, "approved"),
    "archive": (briefs.archive, "archived"),
    "restore": (briefs.restore, "restored"),
}


# ---------- Library ----------

@router.get("", response_class=HTMLResponse)
def library(request: Request, status: str = "", db: Session = Depends(get_db), user: User = Depends(current_user)):
    items = briefs.list_briefs(db, status or None)
    groups = [(title, list(group)) for title, group in groupby(items, key=lambda b: b.job_role.title)]
    return templates.TemplateResponse(request, "briefs/list.html", {
        "user": user, "active": "tasks", "groups": groups, "filters": FILTERS, "status": status,
        "waiting": briefs.count_waiting(db), "labels": briefs.STATUS_LABELS, "time_label": briefs.time_label,
    })


# ---------- New brief ----------

@router.get("/new", response_class=HTMLResponse)
def new_brief(request: Request, role: str = "", db: Session = Depends(get_db), user: User = Depends(current_user)):
    return _form_page(request, db, user, values={"mode": briefs.PDF, "deadline_hours": "48", "job_role_id": role})


@router.post("/new")
async def create_brief(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = await request.form()
    data = briefs.BriefInput.from_form(form)
    try:
        brief = briefs.create_brief(db, data, user, pdf=_upload(form, "instructions_pdf"))
    except briefs.BriefValidationError as exc:
        return _form_page(request, db, user, values=_plain(form), errors=exc.errors, status_code=400)
    except StorageError:
        return _form_page(request, db, user, values=_plain(form), errors=STORAGE_DOWN, status_code=502)
    db.commit()
    return RedirectResponse(f"/briefs/{brief.id}?done=created", status_code=303)


# ---------- One brief ----------

@router.get("/{brief_id}", response_class=HTMLResponse)
def brief_page(brief_id: int, request: Request, done: str | None = None,
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    return _detail_page(request, user, _get_brief(db, brief_id), done=done)


@router.get("/{brief_id}/edit", response_class=HTMLResponse)
def edit_brief(brief_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    brief = _get_brief(db, brief_id)
    if brief.status == TaskBriefStatus.ARCHIVED:
        return RedirectResponse(f"/briefs/{brief.id}", status_code=303)
    return _form_page(request, db, user, brief=brief, values=_values_from(brief))


@router.post("/{brief_id}/edit")
async def save_brief(brief_id: int, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    brief = _get_brief(db, brief_id)
    form = await request.form()
    data = briefs.BriefInput.from_form(form)
    try:
        lost_approval = briefs.update_brief(db, brief, data, user, pdf=_upload(form, "instructions_pdf"))
    except briefs.BriefValidationError as exc:
        return _form_page(request, db, user, brief=brief, values=_plain(form), errors=exc.errors, status_code=400)
    except briefs.BriefError as exc:
        return _detail_page(request, user, brief, error=str(exc), status_code=400)
    except StorageError:
        return _form_page(request, db, user, brief=brief, values=_plain(form), errors=STORAGE_DOWN, status_code=502)
    db.commit()
    return RedirectResponse(f"/briefs/{brief.id}?done={'reapproval' if lost_approval else 'updated'}",
                            status_code=303)


@router.post("/{brief_id}/send-back")
async def send_back(brief_id: int, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    brief = _get_brief(db, brief_id)
    form = await request.form()
    try:
        briefs.send_back(db, brief, user, note=form.get("note"))
    except briefs.BriefError as exc:
        return _detail_page(request, user, brief, error=str(exc), status_code=400)
    db.commit()
    return RedirectResponse(f"/briefs/{brief.id}?done=sent_back", status_code=303)


@router.post("/{brief_id}/{action}")
def brief_action(brief_id: int, action: str, request: Request, back: str = Form(""),
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    if action not in ACTIONS:
        raise HTTPException(status_code=404, detail="Unknown action")
    handler, done = ACTIONS[action]
    brief = _get_brief(db, brief_id)
    try:
        handler(db, brief, user)
    except briefs.BriefError as exc:
        return _detail_page(request, user, brief, error=str(exc), status_code=400)
    db.commit()
    if back == "/approvals?tab=briefs":  # only ever our own page
        flash(request, DONE_MESSAGES[done])
        return RedirectResponse(back, status_code=303)
    return RedirectResponse(f"/briefs/{brief.id}?done={done}", status_code=303)