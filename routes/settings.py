from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import LookupOption, User
from models.enums import LookupCategory
from routes.deps import current_user
from services import lookups
from services.lookups import CATEGORY_INFO, OptionError
from templating import templates

router = APIRouter(prefix="/settings")


def _category(value: str) -> LookupCategory:
    try:
        return LookupCategory(value)
    except ValueError:
        raise HTTPException(status_code=404, detail="List not found") from None


def _get_option(db: Session, option_id: int) -> LookupOption:
    option = db.get(LookupOption, option_id)
    if option is None:
        raise HTTPException(status_code=404, detail="Option not found")
    return option


def _item(db: Session, category: LookupCategory) -> dict:
    info = CATEGORY_INFO[category]
    return {"category": category.value, "title": info["title"], "help": info["help"],
            "options": lookups.list_options(db, category)}


def _card(request, db, category, error=None):
    return templates.TemplateResponse(request, "settings/_lookup_card.html",
                                      {"item": _item(db, category), "error": error})


def _apply(request, db, category, change):
    """Run a list change; on a rule problem, show the message inside that list's card."""
    try:
        change()
    except OptionError as exc:
        return _card(request, db, category, str(exc))
    db.commit()
    return _card(request, db, category)


@router.get("", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    lists = [_item(db, category) for category in CATEGORY_INFO]
    return templates.TemplateResponse(request, "settings/index.html", {
        "user": user, "active": "settings", "lists": lists, "error": None,
    })


@router.post("/lists/{category}", response_class=HTMLResponse)
def add_option(category: str, request: Request, label: str = Form(""),
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    parsed = _category(category)
    return _apply(request, db, parsed, lambda: lookups.add_option(db, parsed, label, actor=user))


@router.post("/options/{option_id}/rename", response_class=HTMLResponse)
def rename_option(option_id: int, request: Request, label: str = Form(""),
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    option = _get_option(db, option_id)
    return _apply(request, db, option.category, lambda: lookups.rename_option(db, option, label, actor=user))


@router.post("/options/{option_id}/move", response_class=HTMLResponse)
def move_option(option_id: int, request: Request, direction: str = Form(...),
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    option = _get_option(db, option_id)
    return _apply(request, db, option.category, lambda: lookups.move_option(db, option, direction, actor=user))


@router.post("/options/{option_id}/toggle", response_class=HTMLResponse)
def toggle_option(option_id: int, request: Request,
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    option = _get_option(db, option_id)
    return _apply(request, db, option.category, lambda: lookups.toggle_option(db, option, actor=user))