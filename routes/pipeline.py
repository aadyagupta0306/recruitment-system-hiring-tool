from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import Application, HiringRound, User, WorkflowStage
from routes.deps import current_user, flash, pop_flash
from services import pipeline
from services import rounds as round_service
from services.pipeline import PipelineError
from templating import templates

router = APIRouter()


def _board_card(request, db, hiring_round, error=None):
    return templates.TemplateResponse(request, "pipeline/_board.html", {
        "board": pipeline.build_board(db, hiring_round), "error": error,
    })


@router.get("/rounds/{round_id}/pipeline", response_class=HTMLResponse)
def pipeline_page(round_id: int, request: Request,
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = db.get(HiringRound, round_id)
    if hiring_round is None:
        raise HTTPException(status_code=404, detail="Hiring round not found")
    if round_service.auto_close_if_past_deadline(db, hiring_round):
        db.commit()
    return templates.TemplateResponse(request, "pipeline/board.html", {
        "user": user, "active": "candidates", "hiring_round": hiring_round,
        "role": hiring_round.job_role, "board": pipeline.build_board(db, hiring_round),
        "error": None, "message": pop_flash(request),
    })


@router.post("/applications/{application_id}/move")
def move_application(application_id: int, request: Request,
                     stage_id: str = Form(""), reason: str = Form(""), view: str = Form("application"),
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Used by both the board (view=board, HTMX) and the application page (normal form)."""
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")

    stage = db.get(WorkflowStage, int(stage_id)) if stage_id.isdigit() else None
    try:
        if stage is None:
            raise PipelineError("Choose a stage to move to.")
        pipeline.move_to_stage(db, application, stage, actor=user, reason=reason)
    except PipelineError as exc:
        if view == "board":
            return _board_card(request, db, application.hiring_round, error=str(exc))
        flash(request, str(exc), "error")
        return RedirectResponse(f"/applications/{application.id}", status_code=303)

    db.commit()
    if view == "board":
        return _board_card(request, db, application.hiring_round)
    flash(request, f"Moved to {stage.name}.")
    return RedirectResponse(f"/applications/{application.id}", status_code=303)