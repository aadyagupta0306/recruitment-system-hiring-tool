from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.connection import get_db
from services import candidate_delete
from models import Application, EmailMessage, StoredFile, User
from models.enums import ApplicationOutcome, LookupCategory, QuestionType, SystemField
from routes.deps import current_user, flash, pop_flash
from services import applications as application_service
from services import forms, lookups, pipeline
from services import outcomes as outcome_service
from services import candidates as candidate_service
from services import tasks as task_service
from services.outcomes import OutcomeError
from services import decision_emails
from services import interviews as interview_service
from services import offers as offer_service
from services import contracts as contract_service
from templating import templates

router = APIRouter()


# ---------- Helpers ----------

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


def _group_label(application: Application) -> str:
    """What 'Previous / Next' moves through: the board column, or the outcome group."""
    if application.outcome in pipeline.ON_BOARD and application.current_stage is not None:
        return application.current_stage.name
    return application.outcome.value.replace("_", " ").capitalize()


# ---------- The application page ----------

@router.get("/applications/{application_id}", response_class=HTMLResponse)
def application_page(application_id: int, request: Request,
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:  # e.g. the button was clicked twice
        flash(request, "That candidate has already been deleted.", "success")
        return RedirectResponse("/candidates", status_code=303)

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
        "group_label": _group_label(application),
        "outcome_actions": outcome_service.available_actions(application),
        "rejection_reasons": lookups.list_options(db, LookupCategory.REJECTION_REASON, active_only=True),
        "message": pop_flash(request),
        "whatsapp": candidate_service.whatsapp_link(application.candidate.phone),
        "task": task_service.panel(db, application, user, base_url=str(request.base_url).rstrip("/")),
        "interviews": interview_service.card(db, application, user, base_url=str(request.base_url).rstrip("/")),
        "offer": offer_service.card(db, application, user),
        "contract": contract_service.card(db, application, user),
    })


# ---------- Decisions (reject, on hold, withdrawn, talent pool, reactivate) ----------

@router.post("/applications/{application_id}/outcome")
def change_outcome(application_id: int, request: Request,
                   outcome: str = Form(""), reason_id: str = Form(""), note: str = Form(""),
                   send_email: str = Form(""),
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    here = f"/applications/{application.id}"

    try:
        new_outcome = ApplicationOutcome(outcome)
    except ValueError:
        flash(request, "Choose what you'd like to do.", "error")
        return RedirectResponse(here, status_code=303)

    name = application.candidate.full_name
    group = _group_label(application)
    prev_id, next_id, _, _ = pipeline.neighbours(db, application)  # worked out before the change

    try:
        outcome_service.change_outcome(db, application, new_outcome, actor=user,
                                       reason_id=int(reason_id) if reason_id.isdigit() else None, note=note)
    except OutcomeError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(here, status_code=303)
    if note.strip():  # a decision note becomes the application's note
        application_service.set_note(db, application, note, user)
    emailed = send_email == "on" and decision_emails.queue_decision(db, application, new_outcome, user) is not None
    db.commit()

    done = outcome_service.DONE_MESSAGES[new_outcome].format(name=name)
    if emailed:
        done += " The email is waiting in Approvals."
    leaves_group = new_outcome not in (ApplicationOutcome.ON_HOLD, ApplicationOutcome.ACTIVE)
    following = (next_id or prev_id) if leaves_group else None
    if following:
        flash(request, f"{done} Next up in {group}.")
        return RedirectResponse(f"/applications/{following}", status_code=303)
    flash(request, done)
    return RedirectResponse(here, status_code=303)



# ---------- "Coordinated on WhatsApp" (a record only) ----------

@router.post("/applications/{application_id}/whatsapp", response_class=HTMLResponse)
def toggle_whatsapp(application_id: int, request: Request,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    candidate_service.toggle_whatsapp(db, application, actor=user)
    db.commit()
    return templates.TemplateResponse(request, "applications/_whatsapp.html", {"application": application})

# ---------- The founder note ----------

@router.post("/applications/{application_id}/note", response_class=HTMLResponse)
def save_note(application_id: int, request: Request, note: str = Form(""),
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    application_service.set_note(db, application, note, user)
    db.commit()
    return templates.TemplateResponse(request, "applications/_note.html",
                                      {"application": application, "saved": True})

@router.post("/applications/{application_id}/delete-candidate")
def delete_candidate(application_id: int, request: Request, confirm: str = Form(""),
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    name = application.candidate.full_name
    try:
        result = candidate_delete.delete_candidate(db, application.candidate, user, confirm)
    except candidate_delete.DeleteError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/applications/{application_id}", status_code=303)
    db.commit()
    candidate_delete.clean_up_outside(db, result)
    flash(request, f"{name} and all their data have been deleted.", "success")
    return RedirectResponse("/candidates", status_code=303)