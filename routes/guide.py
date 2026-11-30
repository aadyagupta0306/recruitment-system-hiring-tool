from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from jinja2 import TemplateNotFound

from models import User
from routes.deps import current_user
from services import guide
from templating import templates

router = APIRouter(prefix="/help")


@router.get("", response_class=HTMLResponse)
def guide_home(request: Request, q: str = "", user: User = Depends(current_user)):
    return templates.TemplateResponse(request, "guide/index.html", {
        "active": "help", "user": user, "q": q, "groups": guide.grouped(),
        "quick": [t for t in guide.TOPICS if t.quick], "index": guide.search_index(),
    })


@router.get("/{slug}", response_class=HTMLResponse)
def guide_page(slug: str, request: Request, user: User = Depends(current_user)):
    section = guide.SECTION_BY_SLUG.get(slug)
    if section is None:
        raise HTTPException(status_code=404, detail="That help page doesn't exist.")
    template = f"guide/{slug}.html"
    try:
        templates.get_template(template)
    except TemplateNotFound:
        template = "guide/_soon.html"  # not written yet
    before, after = guide.neighbours(slug)
    return templates.TemplateResponse(request, template, {
        "active": "help", "user": user, "section": section, "topics": guide.topics_for(slug),
        "groups": guide.grouped(), "before": before, "after": after,
    })