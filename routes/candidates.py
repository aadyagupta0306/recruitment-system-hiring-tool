from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import User
from routes.deps import current_user
from services import candidates as candidate_service
from services.candidates import FLAG_LABELS, OUTCOME_LABELS, Filters
from templating import templates

router = APIRouter()


@router.get("/candidates", response_class=HTMLResponse)
def candidates_page(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    filters = Filters.from_query(request.query_params)
    rows, total = candidate_service.search(db, filters)
    context = {
        "user": user, "active": "candidates", "filters": filters,
        "rows": rows, "total": total,
        "flagged": candidate_service.flagged_candidate_ids(db, {a.candidate_id for a in rows}),
        "outcome_labels": OUTCOME_LABELS, "flag_labels": FLAG_LABELS,
        **candidate_service.filter_choices(db),
    }
    # HTMX filter updates only need the results table; a normal visit gets the whole page
    is_partial = request.headers.get("HX-Request") and not request.headers.get("HX-History-Restore-Request")
    template = "candidates/_results.html" if is_partial else "candidates/list.html"
    return templates.TemplateResponse(request, template, context)