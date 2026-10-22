from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import HiringRound, JobRole, User, WorkflowStage
from models.enums import RecordStatus
from routes.deps import current_user, flash, pop_flash
from services import rounds as round_service
from services import workflow
from services.rounds import RoundActionError, RoundInput, RoundValidationError
from services.workflow import STAGE_TYPE_CHOICES, WorkflowError
from templating import templates
from services import forms as form_service
from services import applications as application_service

router = APIRouter()


# ---------- Lookups ----------

def _get_role(db: Session, role_id: int) -> JobRole:
    role = db.get(JobRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


def _get_round(db: Session, round_id: int) -> HiringRound:
    hiring_round = db.get(HiringRound, round_id)
    if hiring_round is None:
        raise HTTPException(status_code=404, detail="Hiring round not found")
    return hiring_round


def _get_stage(db: Session, stage_id: int) -> WorkflowStage:
    stage = db.get(WorkflowStage, stage_id)
    if stage is None:
        raise HTTPException(status_code=404, detail="Stage not found")
    return stage


# ---------- Round form (create + edit) ----------

def _new_labels(role):
    return {"heading": "New hiring round", "form_action": f"/roles/{role.id}/rounds/new",
            "submit_label": "Create round", "back_url": f"/roles/{role.id}", "is_new": True}


def _edit_labels(hiring_round):
    return {"heading": f"Edit {hiring_round.name}", "form_action": f"/rounds/{hiring_round.id}/edit",
            "submit_label": "Save changes", "back_url": f"/rounds/{hiring_round.id}", "is_new": False}


def _form_page(request, user, role, values, errors, labels, status_code=200):
    context = {"user": user, "active": "roles", "role": role, "values": values, "errors": errors}
    context.update(labels)
    return templates.TemplateResponse(request, "rounds/form.html", context, status_code=status_code)


@router.get("/roles/{role_id}/rounds/new", response_class=HTMLResponse)
def new_round_page(role_id: int, request: Request,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    defaults = {"response_days": "5", "task_policy": "inherit", "interview_rounds": "inherit"}
    return _form_page(request, user, role, defaults, {}, _new_labels(role))


@router.post("/roles/{role_id}/rounds/new", response_class=HTMLResponse)
async def create_round(role_id: int, request: Request,
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    values = dict(await request.form())
    try:
        hiring_round = round_service.create_round(db, role, RoundInput.from_form(values), actor=user)
    except RoundValidationError as exc:
        return _form_page(request, user, role, values, exc.errors, _new_labels(role), status_code=400)
    except RoundActionError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/roles/{role.id}", status_code=303)
    db.commit()
    flash(request, "Hiring round created as a draft, with a starting workflow.")
    return RedirectResponse(f"/rounds/{hiring_round.id}", status_code=303)


@router.get("/rounds/{round_id}/edit", response_class=HTMLResponse)
def edit_round_page(round_id: int, request: Request,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = _get_round(db, round_id)
    return _form_page(request, user, hiring_round.job_role, round_service.round_to_values(hiring_round),
                      {}, _edit_labels(hiring_round))


@router.post("/rounds/{round_id}/edit", response_class=HTMLResponse)
async def edit_round(round_id: int, request: Request,
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = _get_round(db, round_id)
    values = dict(await request.form())
    try:
        round_service.update_round(db, hiring_round, RoundInput.from_form(values), actor=user)
    except RoundValidationError as exc:
        return _form_page(request, user, hiring_round.job_role, values, exc.errors,
                          _edit_labels(hiring_round), status_code=400)
    except RoundActionError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/rounds/{hiring_round.id}", status_code=303)
    db.commit()
    flash(request, "Changes saved.")
    return RedirectResponse(f"/rounds/{hiring_round.id}", status_code=303)


# ---------- Round page and status ----------

@router.get("/rounds/{round_id}", response_class=HTMLResponse)
def round_page(round_id: int, request: Request,
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = _get_round(db, round_id)
    if round_service.auto_close_if_past_deadline(db, hiring_round):
        db.commit()
    return templates.TemplateResponse(request, "rounds/detail.html", {
        "user": user, "active": "roles",
        "hiring_round": hiring_round, "role": hiring_round.job_role,
        "actions": round_service.available_actions(hiring_round),
        "task_policy": round_service.effective_task_policy(hiring_round),
        "interview_rounds": round_service.effective_interview_rounds(hiring_round),
        "stage_types": STAGE_TYPE_CHOICES,
        "form": form_service.get_form(db, hiring_round),
        "form_state": (form_service.state_label(f) if (f := form_service.get_form(db, hiring_round)) else None),
        "error": None,
        "message": pop_flash(request),
        "applications": application_service.list_for_round(db, hiring_round),
        "application_count": application_service.count_for_round(db, hiring_round),
    })


@router.post("/rounds/{round_id}/status")
def change_round_status(round_id: int, request: Request, status: str = Form(...),
                        db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = _get_round(db, round_id)
    try:
        new_status = RecordStatus(status)
        round_service.change_status(db, hiring_round, new_status, actor=user)
    except ValueError as exc:  # covers RoundActionError and a bad status value
        flash(request, str(exc) if isinstance(exc, RoundActionError) else "That isn't a valid status.", "error")
        return RedirectResponse(f"/rounds/{hiring_round.id}", status_code=303)
    db.commit()
    flash(request, round_service.DONE_MESSAGES[new_status])
    return RedirectResponse(f"/rounds/{hiring_round.id}", status_code=303)


# ---------- Workflow (HTMX: each returns just the workflow card) ----------

def _workflow_card(request, hiring_round, error=None):
    return templates.TemplateResponse(request, "rounds/_workflow.html", {
        "hiring_round": hiring_round, "stage_types": STAGE_TYPE_CHOICES, "error": error,
    })


def _apply(request, db, hiring_round, change):
    """Run a workflow change; on a rule problem, show the message inside the card."""
    try:
        change()
    except WorkflowError as exc:
        return _workflow_card(request, hiring_round, str(exc))
    db.commit()
    return _workflow_card(request, hiring_round)


@router.post("/rounds/{round_id}/stages", response_class=HTMLResponse)
def add_stage(round_id: int, request: Request, name: str = Form(""), stage_type: str = Form("custom"),
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = _get_round(db, round_id)
    return _apply(request, db, hiring_round,
                  lambda: workflow.add_stage(db, hiring_round, name, stage_type, actor=user))


@router.post("/stages/{stage_id}/edit", response_class=HTMLResponse)
def edit_stage(stage_id: int, request: Request, name: str = Form(""), stage_type: str = Form("custom"),
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    stage = _get_stage(db, stage_id)
    return _apply(request, db, stage.hiring_round,
                  lambda: workflow.update_stage(db, stage, name, stage_type, actor=user))


@router.post("/stages/{stage_id}/move", response_class=HTMLResponse)
def move_stage(stage_id: int, request: Request, direction: str = Form(...),
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    stage = _get_stage(db, stage_id)
    return _apply(request, db, stage.hiring_round,
                  lambda: workflow.move_stage(db, stage, direction, actor=user))


@router.post("/stages/{stage_id}/delete", response_class=HTMLResponse)
def delete_stage(stage_id: int, request: Request,
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    stage = _get_stage(db, stage_id)
    hiring_round = stage.hiring_round
    return _apply(request, db, hiring_round,
                  lambda: workflow.remove_stage(db, stage, actor=user))



# ---------- Duplicate ----------

@router.post("/rounds/{round_id}/duplicate")
def duplicate_round(round_id: int, request: Request,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    source = _get_round(db, round_id)
    try:
        copy = round_service.duplicate_round(db, source, actor=user)
    except RoundActionError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/rounds/{source.id}", status_code=303)
    db.commit()
    flash(request, "Copy created as a draft with the same workflow. Use Edit round to set its name and dates.")
    return RedirectResponse(f"/rounds/{copy.id}", status_code=303)