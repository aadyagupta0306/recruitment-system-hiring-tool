from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.connection import get_db
from models import Application, EmailMessage, StoredFile, User
from models.enums import QuestionType, SystemField
from routes.deps import current_user, pop_flash
from services import applications as application_service
from services import forms, pipeline
from templating import templates

router = APIRouter()


def _file_kind(content_type: str) -> str:
    """'pdf' and 'image' can be shown in the viewer; anything else is downloaded."""
    if content_type == "application/pdf":
        return "pdf"
    return "image" if content_type.startswith("image/") else "other"


def _file_item(db: Session, value) -> dict | None:
    stored = db.get(StoredFile, value.get("file_id")) if isinstance(value, dict) else None
    if stored is None:
        return None
    return {"id": stored.id, "filename": stored.original_filename, "kind": _file_kind(stored.content_type)}


@router.get("/applications/{application_id}", response_class=HTMLResponse)
def application_page(application_id: int, request: Request,
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")

    answers = {a.question_id: a.value for a in application.answers}
    rows, cv, portfolio = [], None, None
    for question in forms.ordered_questions(application.form_version):
        value = answers.get(question.id)
        file = _file_item(db, value) if question.question_type == QuestionType.FILE_UPLOAD else None
        if question.system_key == SystemField.RESUME and file and cv is None:
            cv = file
        if question.system_key == SystemField.PORTFOLIO:
            portfolio = value
        rows.append({"question": question, "answer": application_service.display_answer(question, value),
                     "file": file})

    prev_id, next_id, position, total = pipeline.neighbours(db, application)
    on_board = application.outcome in pipeline.ON_BOARD and application.current_stage is not None
    group_label = (application.current_stage.name if on_board
                   else application.outcome.value.replace("_", " ").capitalize())
    upcoming = pipeline.next_stage(application)
    emails = db.scalars(select(EmailMessage).where(EmailMessage.application_id == application.id)
                        .order_by(EmailMessage.id)).all()

    return templates.TemplateResponse(request, "applications/detail.html", {
        "user": user, "active": "candidates",
        "application": application, "candidate": application.candidate,
        "hiring_round": application.hiring_round, "role": application.hiring_round.job_role,
        "rows": rows, "cv": cv, "portfolio": portfolio, "emails": emails,
        "flags": application_service.duplicate_flags_for(db, application.candidate),
        "other_applications": [a for a in application.candidate.applications if a.id != application.id],
        "stages": pipeline.ordered_stages(application.hiring_round),
        "next_stage_id": upcoming.id if upcoming else None,
        "history": pipeline.history_for(application),
        "prev_id": prev_id, "next_id": next_id, "position": position, "total": total,
        "group_label": group_label,
        "message": pop_flash(request),
    })