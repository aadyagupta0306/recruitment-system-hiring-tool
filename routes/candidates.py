from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from database.connection import get_db
from models import Application, Candidate, DuplicateFlag, HiringRound, User
from models.enums import DuplicateStatus
from routes.deps import current_user, flash, pop_flash
from services import candidates as candidate_service
from services.candidates import FLAG_LABELS, OUTCOME_LABELS, CandidateError, Filters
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


@router.get("/candidates/{candidate_id}", response_class=HTMLResponse)
def candidate_profile(candidate_id: int, request: Request,
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    candidate = db.get(Candidate, candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Candidate not found")
    applications = db.scalars(
        select(Application).where(Application.candidate_id == candidate.id)
        .options(selectinload(Application.hiring_round).selectinload(HiringRound.job_role),
                 selectinload(Application.current_stage))
        .order_by(Application.submitted_at.desc())).all()
    flags = candidate_service.flags_for(db, candidate)
    return templates.TemplateResponse(request, "candidates/profile.html", {
        "user": user, "active": "candidates", "candidate": candidate, "applications": applications,
        "open_flags": [f for f in flags if f["flag"].status == DuplicateStatus.OPEN],
        "resolved_flags": [f for f in flags if f["flag"].status != DuplicateStatus.OPEN],
        "whatsapp": candidate_service.whatsapp_link(candidate.phone),
        "message": pop_flash(request),
    })


@router.post("/duplicate-flags/{flag_id}/resolve")
def resolve_duplicate(flag_id: int, request: Request,
                      decision: str = Form(""), back: int = Form(...),
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    flag = db.get(DuplicateFlag, flag_id)
    if flag is None:
        raise HTTPException(status_code=404, detail="Flag not found")
    try:
        candidate_service.resolve_flag(db, flag, DuplicateStatus(decision) if decision else None, actor=user)
    except (CandidateError, ValueError) as exc:
        flash(request, str(exc) if isinstance(exc, CandidateError) else "Choose an option.", "error")
        return RedirectResponse(f"/candidates/{back}", status_code=303)
    db.commit()
    flash(request, "Marked as the same person. Their profiles are now linked."
          if flag.status == DuplicateStatus.SAME_PERSON else "Marked as different people.")
    return RedirectResponse(f"/candidates/{back}", status_code=303)
