from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.connection import get_db
from models import Application, EmailMessage, User
from routes.deps import current_user, pop_flash
from services import applications as application_service
from services import forms, pipeline
from templating import templates

router = APIRouter()


@router.get("/applications/{application_id}", response_class=HTMLResponse)
def application_page(application_id: int, request: Request,
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")

    answers = {a.question_id: a.value for a in application.answers}
    rows = [{"question": q, "answer": application_service.display_answer(q, answers.get(q.id))}
            for q in forms.ordered_questions(application.form_version)]
    emails = db.scalars(select(EmailMessage).where(EmailMessage.application_id == application.id)
                        .order_by(EmailMessage.id)).all()
    upcoming = pipeline.next_stage(application)

    return templates.TemplateResponse(request, "applications/detail.html", {
        "user": user, "active": "candidates",
        "application": application, "candidate": application.candidate,
        "hiring_round": application.hiring_round, "role": application.hiring_round.job_role,
        "rows": rows, "emails": emails,
        "flags": application_service.duplicate_flags_for(db, application.candidate),
        "other_applications": [a for a in application.candidate.applications if a.id != application.id],
        "stages": pipeline.ordered_stages(application.hiring_round),
        "next_stage_id": upcoming.id if upcoming else None,
        "history": pipeline.history_for(application),
        "message": pop_flash(request),
    })