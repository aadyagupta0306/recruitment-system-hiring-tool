from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import FormVersion, HiringRound, Question, User
from models import Form as ApplicationForm
from models.enums import FormVersionStatus, SystemField
from routes.deps import current_user, flash, pop_flash
from services import forms
from services.forms import (FILE_TYPE_CHOICES, QUESTION_TYPE_CHOICES, FormError, QuestionInput,
                            QuestionValidationError)
from templating import templates
from routes.public import render_apply_page
from services import apply as apply_service
from services import rounds as round_service

router = APIRouter()

DEFAULT_NEW_QUESTION = {"question_type": "short_text", "is_required": True,
                        "allowed_types": ["pdf"], "max_size_mb": "10"}


# ---------- Lookups ----------

def _get(db: Session, model, object_id: int, what: str):
    obj = db.get(model, object_id)
    if obj is None:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return obj


def _version_to_show(form, number: int | None) -> FormVersion:
    if number is not None:
        match = next((v for v in form.versions if v.version_number == number), None)
        if match is not None:
            return match
    return forms.draft_version(form) or forms.published_version(form) or forms.versions(form)[-1]


# ---------- The questions card (HTMX swaps just this) ----------

def _questions_context(version: FormVersion, error=None, add_values=None) -> dict:
    return {
        "version": version,
        "editable": version.status == FormVersionStatus.DRAFT,
        "questions": [{"q": q, "values": forms.question_to_values(q)} for q in forms.ordered_questions(version)],
        "question_types": QUESTION_TYPE_CHOICES,
        "type_labels": dict(QUESTION_TYPE_CHOICES),
        "file_types": FILE_TYPE_CHOICES,
        "error": error,
        "add_values": add_values or DEFAULT_NEW_QUESTION,
        "has_portfolio": any(q.system_key == SystemField.PORTFOLIO for q in version.questions),
    }


def _questions_card(request, version, error=None, add_values=None):
    return templates.TemplateResponse(request, "forms/_questions.html",
                                      _questions_context(version, error, add_values))


def _change(request, db, version, change):
    """Run a question change; on a rule problem, show the message inside the card."""
    try:
        change()
    except FormError as exc:
        return _questions_card(request, version, error=str(exc))
    db.commit()
    return _questions_card(request, version)


# ---------- Create + builder page ----------

@router.post("/rounds/{round_id}/form")
def create_form(round_id: int, request: Request,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    hiring_round = _get(db, HiringRound, round_id, "Hiring round")
    existing = forms.get_form(db, hiring_round)
    if existing is not None:
        return RedirectResponse(f"/forms/{existing.id}", status_code=303)
    form = forms.create_form(db, hiring_round, actor=user)
    db.commit()
    flash(request, "Form created with the required questions. Add your own, then publish.")
    return RedirectResponse(f"/forms/{form.id}", status_code=303)


@router.get("/forms/{form_id}", response_class=HTMLResponse)
def builder_page(form_id: int, request: Request, version: int | None = None,
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    if round_service.auto_close_if_past_deadline(db, form.hiring_round):
        db.commit()
    shown = _version_to_show(form, version)
    draft = forms.draft_version(form)
    context = {
        "user": user, "active": "roles", "form": form,
        "hiring_round": form.hiring_round, "role": form.hiring_round.job_role,
        "versions": forms.versions(form), "shown": shown, "draft": draft,
        "published": forms.published_version(form),
        "problems": forms.publish_problems(db, draft) if draft else [],
        "state": forms.state_label(form), "message": pop_flash(request),
        "closed": forms.closed_version(form),
    }
    accepting, reason, _ = apply_service.availability(db, form.hiring_round)
    context["public_url"] = str(request.url_for("apply_page", token=form.hiring_round.public_token))
    context["accepting"] = accepting
    context["availability_note"] = apply_service.AVAILABILITY_NOTES[reason or "open"]
    context.update(_questions_context(shown))
    return templates.TemplateResponse(request, "forms/builder.html", context)


# ---------- Form-level actions (normal page reloads) ----------

@router.post("/forms/{form_id}/details")
def update_details(form_id: int, request: Request, title: str = Form(""), intro_text: str = Form(""),
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    try:
        forms.update_form_details(db, form, title, intro_text, actor=user)
    except FormError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/forms/{form.id}", status_code=303)
    db.commit()
    flash(request, "Form details saved.")
    return RedirectResponse(f"/forms/{form.id}", status_code=303)


@router.post("/forms/{form_id}/publish")
def publish(form_id: int, request: Request,
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    draft = forms.draft_version(form)
    if draft is None:
        flash(request, "There's no draft to publish.", "error")
        return RedirectResponse(f"/forms/{form.id}", status_code=303)
    try:
        forms.publish(db, draft, actor=user)
    except FormError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/forms/{form.id}", status_code=303)
    db.commit()
    flash(request, f"Version {draft.version_number} is live.")
    return RedirectResponse(f"/forms/{form.id}", status_code=303)


@router.post("/forms/{form_id}/new-draft")
def new_draft(form_id: int, request: Request,
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    try:
        draft = forms.start_new_draft(db, form, actor=user)
    except FormError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/forms/{form.id}", status_code=303)
    db.commit()
    flash(request, f"Draft v{draft.version_number} started. Candidates keep seeing the live version until you publish.")
    return RedirectResponse(f"/forms/{form.id}", status_code=303)


@router.post("/forms/{form_id}/discard")
def discard(form_id: int, request: Request,
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    draft = forms.draft_version(form)
    try:
        if draft is None:
            raise FormError("There's no draft to discard.")
        forms.discard_draft(db, draft, actor=user)
    except FormError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/forms/{form.id}", status_code=303)
    db.commit()
    flash(request, "Draft discarded.")
    return RedirectResponse(f"/forms/{form.id}", status_code=303)


# ---------- Question actions (HTMX) ----------

@router.post("/form-versions/{version_id}/questions", response_class=HTMLResponse)
async def add_question(version_id: int, request: Request,
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    version = _get(db, FormVersion, version_id, "Form version")
    form_data = await request.form()
    values, allowed = dict(form_data), form_data.getlist("allowed_types")
    try:
        forms.add_question(db, version, QuestionInput.from_form(values, allowed), actor=user)
    except QuestionValidationError as exc:
        typed = {**values, "allowed_types": allowed, "is_required": "is_required" in form_data}
        return _questions_card(request, version, error=" ".join(exc.errors.values()), add_values=typed)
    except FormError as exc:
        return _questions_card(request, version, error=str(exc))
    db.commit()
    return _questions_card(request, version)


@router.post("/questions/{question_id}/edit", response_class=HTMLResponse)
async def edit_question(question_id: int, request: Request,
                        db: Session = Depends(get_db), user: User = Depends(current_user)):
    question = _get(db, Question, question_id, "Question")
    version = question.form_version
    form_data = await request.form()
    try:
        data = QuestionInput.from_form(dict(form_data), form_data.getlist("allowed_types"),
                                       is_system=question.system_key is not None,
                                       system_file=question.system_key == SystemField.RESUME)
        forms.update_question(db, question, data, actor=user)
    except QuestionValidationError as exc:
        return _questions_card(request, version, error=" ".join(exc.errors.values()))
    except FormError as exc:
        return _questions_card(request, version, error=str(exc))
    db.commit()
    return _questions_card(request, version)


@router.post("/questions/{question_id}/move", response_class=HTMLResponse)
def move_question(question_id: int, request: Request, direction: str = Form(...),
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    question = _get(db, Question, question_id, "Question")
    return _change(request, db, question.form_version,
                   lambda: forms.move_question(db, question, direction, actor=user))


@router.post("/questions/{question_id}/delete", response_class=HTMLResponse)
def delete_question(question_id: int, request: Request,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    question = _get(db, Question, question_id, "Question")
    version = question.form_version
    return _change(request, db, version, lambda: forms.remove_question(db, question, actor=user))


@router.post("/form-versions/{version_id}/portfolio", response_class=HTMLResponse)
def restore_portfolio(version_id: int, request: Request,
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    version = _get(db, FormVersion, version_id, "Form version")
    return _change(request, db, version, lambda: forms.restore_portfolio(db, version, actor=user))



# ---------- Preview ----------

@router.get("/forms/{form_id}/preview", response_class=HTMLResponse)
def preview(form_id: int, request: Request, version: int | None = None,
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    return render_apply_page(request, form.hiring_round, _version_to_show(form, version), preview=True)



# ---------- Close / reopen ----------

@router.post("/forms/{form_id}/close")
def close_form(form_id: int, request: Request,
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    try:
        forms.close_form(db, form, actor=user)
    except FormError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/forms/{form.id}", status_code=303)
    db.commit()
    flash(request, "Form closed. The public link has stopped accepting applications.")
    return RedirectResponse(f"/forms/{form.id}", status_code=303)


@router.post("/forms/{form_id}/reopen")
def reopen_form(form_id: int, request: Request,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = _get(db, ApplicationForm, form_id, "Form")
    try:
        version = forms.reopen_form(db, form, actor=user)
    except FormError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/forms/{form.id}", status_code=303)
    db.commit()
    flash(request, f"Version {version.version_number} is live again.")
    return RedirectResponse(f"/forms/{form.id}", status_code=303)