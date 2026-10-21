from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import User
from models.enums import RecordStatus
from routes.deps import current_user
from services import roles as role_service
from services.roles import COMPENSATION_UNITS, RoleInput, RoleValidationError
from templating import templates

router = APIRouter(prefix="/roles")

STATUS_TABS = [
    ("all", "All"), ("open", "Open"), ("draft", "Draft"),
    ("paused", "Paused"), ("closed", "Closed"), ("archived", "Archived"),
]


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


def _form_page(request, db, user, values, errors, status_code=200):
    return templates.TemplateResponse(request, "roles/form.html", {
        "user": user, "active": "roles", "values": values, "errors": errors,
        "founders": role_service.list_founders(db), "units": COMPENSATION_UNITS,
    }, status_code=status_code)


@router.get("/new", response_class=HTMLResponse)
def new_role_page(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    defaults = {
        "employment_type": "intern", "default_task_policy": "optional",
        "default_interview_rounds": "1", "portfolio_required": True,
        "owner_id": str(user.id), "compensation_unit": "per month",
    }
    return _form_page(request, db, user, defaults, {})


@router.post("/new", response_class=HTMLResponse)
async def create_role(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = await request.form()
    values = dict(form)
    values["portfolio_required"] = "portfolio_required" in form  # unticked boxes aren't sent at all
    try:
        role = role_service.create_role(db, RoleInput.from_form(values), actor=user)
    except RoleValidationError as exc:
        return _form_page(request, db, user, values, exc.errors, status_code=400)
    db.commit()
    return RedirectResponse(f"/roles?created={role.id}", status_code=303)