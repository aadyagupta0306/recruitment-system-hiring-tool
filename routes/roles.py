from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import JobRole, User
from models.enums import RecordStatus
from routes.deps import current_user, flash, pop_flash
from services import roles as role_service
from services.roles import COMPENSATION_UNITS, RoleActionError, RoleInput, RoleValidationError
from templating import templates

router = APIRouter(prefix="/roles")

STATUS_TABS = [
    ("all", "All"), ("open", "Open"), ("draft", "Draft"),
    ("paused", "Paused"), ("closed", "Closed"), ("archived", "Archived"),
]


def _get_role(db: Session, role_id: int) -> JobRole:
    role = db.get(JobRole, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


def _read_form(form) -> dict:
    values = dict(form)
    values["portfolio_required"] = "portfolio_required" in form  # unticked boxes aren't sent at all
    return values


def _form_page(request, db, user, values, errors, *, heading, form_action, submit_label,
               is_new, back_url, status_code=200):
    return templates.TemplateResponse(request, "roles/form.html", {
        "user": user, "active": "roles", "values": values, "errors": errors,
        "founders": role_service.list_founders(db), "units": COMPENSATION_UNITS,
        "heading": heading, "form_action": form_action, "submit_label": submit_label,
        "is_new": is_new, "back_url": back_url,
    }, status_code=status_code)


# ---------- List ----------

@router.get("", response_class=HTMLResponse)
def roles_page(request: Request, status: str = "all",
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    if status not in dict(STATUS_TABS):
        status = "all"
    rows = role_service.list_roles(db, None if status == "all" else RecordStatus(status))
    return templates.TemplateResponse(request, "roles/list.html", {
        "user": user, "active": "roles", "rows": rows, "tabs": STATUS_TABS,
        "current": status, "counts": role_service.count_by_status(db),
    })


# ---------- Create ----------

@router.get("/new", response_class=HTMLResponse)
def new_role_page(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    defaults = {
        "employment_type": "intern", "default_task_policy": "optional",
        "default_interview_rounds": "1", "portfolio_required": True,
        "owner_id": str(user.id), "compensation_unit": "per month",
    }
    return _form_page(request, db, user, defaults, {}, heading="New role",
                      form_action="/roles/new", submit_label="Create role",
                      is_new=True, back_url="/roles")


@router.post("/new", response_class=HTMLResponse)
async def create_role(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    values = _read_form(await request.form())
    try:
        role = role_service.create_role(db, RoleInput.from_form(values), actor=user)
    except RoleValidationError as exc:
        return _form_page(request, db, user, values, exc.errors, heading="New role",
                          form_action="/roles/new", submit_label="Create role",
                          is_new=True, back_url="/roles", status_code=400)
    db.commit()
    flash(request, "Role created as a draft.")
    return RedirectResponse(f"/roles/{role.id}", status_code=303)


# ---------- One role ----------

@router.get("/{role_id}", response_class=HTMLResponse)
def role_page(role_id: int, request: Request,
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    return templates.TemplateResponse(request, "roles/detail.html", {
        "user": user, "active": "roles", "role": role,
        "actions": role_service.available_actions(role),
        "message": pop_flash(request),
    })


@router.post("/{role_id}/status")
def change_role_status(role_id: int, request: Request, status: str = Form(...),
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    try:
        new_status = RecordStatus(status)
    except ValueError:
        flash(request, "That isn't a valid status.", "error")
        return RedirectResponse(f"/roles/{role.id}", status_code=303)
    try:
        role_service.change_status(db, role, new_status, actor=user)
    except RoleActionError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/roles/{role.id}", status_code=303)
    db.commit()
    flash(request, role_service.STATUS_DONE_MESSAGES[new_status])
    return RedirectResponse(f"/roles/{role.id}", status_code=303)


# ---------- Edit ----------

@router.get("/{role_id}/edit", response_class=HTMLResponse)
def edit_role_page(role_id: int, request: Request,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    return _form_page(request, db, user, role_service.role_to_values(role), {},
                      heading=f"Edit {role.title}", form_action=f"/roles/{role.id}/edit",
                      submit_label="Save changes", is_new=False, back_url=f"/roles/{role.id}")


@router.post("/{role_id}/edit", response_class=HTMLResponse)
async def edit_role(role_id: int, request: Request,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    role = _get_role(db, role_id)
    values = _read_form(await request.form())
    try:
        role_service.update_role(db, role, RoleInput.from_form(values), actor=user)
    except RoleValidationError as exc:
        return _form_page(request, db, user, values, exc.errors,
                          heading=f"Edit {role.title}", form_action=f"/roles/{role.id}/edit",
                          submit_label="Save changes", is_new=False,
                          back_url=f"/roles/{role.id}", status_code=400)
    db.commit()
    flash(request, "Changes saved.")
    return RedirectResponse(f"/roles/{role.id}", status_code=303)



# ---------- Duplicate ----------

@router.post("/{role_id}/duplicate")
def duplicate_role(role_id: int, request: Request,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    source = _get_role(db, role_id)
    copy = role_service.duplicate_role(db, source, actor=user)
    db.commit()
    flash(request, "Copy created as a draft. Use Edit role to rename it and change anything that's different.")
    return RedirectResponse(f"/roles/{copy.id}", status_code=303)