from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import HiringRound, JobRole, User
from models.enums import RecordStatus
from routes.deps import current_user, flash, pop_flash
from services import rounds as round_service
from services.rounds import RoundActionError, RoundInput, RoundValidationError
from templating import templates

router = APIRouter()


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


def _form_page(request, user, role, values, errors, status_code=200):
    return templates.TemplateResponse(request, "rounds/form.html", {
        "user": user, "active": "roles", "role": role, "values": values, "errors": errors,
    }, status_code=status_code)


@router.get("/roles/{role_id}/rounds/new", response_class=HTMLResponse)
def new_round_page(role_id: int, request: Request,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    defaults = {"response_days": "5", "task_policy": "inherit", "interview_rounds": "inherit"}
    return _form_page(request, user, role, defaults, {})


@router.post("/roles/{role_id}/rounds/new", response_class=HTMLResponse)
async def create_round(role_id: int, request: Request,
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    values = dict(await request.form())
    try:
        hiring_round = round_service.create_round(db, role, RoundInput.from_form(values), actor=user)
    except RoundValidationError as exc:
        return _form_page(request, user, role, values, exc.errors, status_code=400)
    except RoundActionError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/roles/{role.id}", status_code=303)
    db.commit()
    flash(request, "Hiring round created as a draft, with a starting workflow.")
    return RedirectResponse(f"/rounds/{hiring_round.id}", status_code=303)


@router.get("/rounds/{round_id}", response_class=HTMLResponse)
def round_page(round_id: int, request: Request,
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = _get_round(db, round_id)
    return templates.TemplateResponse(request, "rounds/detail.html", {
        "user": user, "active": "roles",
        "hiring_round": hiring_round, "role": hiring_round.job_role,
        "actions": round_service.available_actions(hiring_round),
        "task_policy": round_service.effective_task_policy(hiring_round),
        "interview_rounds": round_service.effective_interview_rounds(hiring_round),
        "message": pop_flash(request),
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