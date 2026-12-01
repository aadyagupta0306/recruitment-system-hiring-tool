from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.connection import get_db
from models.enums import QuestionType, SystemField
from services import applications as application_service
from services import apply as apply_service
from services import forms, storage
from services import rounds as round_service
from templating import templates

router = APIRouter()

EMPLOYMENT_LABELS = {"intern": "Internship", "freelancer": "Freelance", "part_time": "Part-time", "full_time": "Full-time"}


def render_apply_page(request, hiring_round, version, *, values=None, errors=None, consent_error=None,
                      consent_checked=False, general_error=None, preview=False, status_code=200):
    """The application page. Also used by the founders' Preview button."""
    questions = forms.ordered_questions(version)
    return templates.TemplateResponse(request, "public/apply.html", {
        "hiring_round": hiring_round, "role": hiring_round.job_role,
        "form": version.form, "version": version,
        "fields": [{"q": q, "accept": apply_service.accept_attribute(q)} for q in questions],
        "values": values or {}, "errors": errors or {},
        "consent_error": consent_error, "consent_checked": consent_checked,
        "general_error": general_error,
        "has_files": any(q.question_type == QuestionType.FILE_UPLOAD for q in questions),
        "employment_label": EMPLOYMENT_LABELS[hiring_round.job_role.employment_type.value],
        "preview": preview,
    }, status_code=status_code)


def _find_or_404(db, token):
    hiring_round = apply_service.find_round(db, token)
    if hiring_round is None:
        raise HTTPException(status_code=404, detail="This link doesn't exist.")
    return hiring_round


def _unavailable(request, hiring_round, reason):
    return templates.TemplateResponse(request, "public/unavailable.html", {
        "hiring_round": hiring_round, "role": hiring_round.job_role, "reason": reason,
    })


def _thanks(request, hiring_round, first_name="", email=None):
    return templates.TemplateResponse(request, "public/applied.html", {
        "hiring_round": hiring_round, "role": hiring_round.job_role,
        "first_name": first_name, "email": email,
    })


def _already_applied(request, hiring_round):
    return templates.TemplateResponse(request, "public/already_applied.html", {
        "hiring_round": hiring_round, "role": hiring_round.job_role,
    })


def _discard_files(result):
    """Delete files from storage if the application didn't get saved."""
    if result is None:
        return
    for path in result.uploaded_paths:
        try:
            storage.get_store().delete(path)
        except storage.StorageError:
            pass


@router.get("/apply/{token}", response_class=HTMLResponse, name="apply_page")
def apply_page(token: str, request: Request, db: Session = Depends(get_db)):
    hiring_round = _find_or_404(db, token)
    if round_service.auto_close_if_past_deadline(db, hiring_round):
        db.commit()
    accepting, reason, version = apply_service.availability(db, hiring_round)
    if not accepting:
        return _unavailable(request, hiring_round, reason)
    return render_apply_page(request, hiring_round, version)


@router.post("/apply/{token}", response_class=HTMLResponse)
async def submit_application(token: str, request: Request, db: Session = Depends(get_db)):
    hiring_round = _find_or_404(db, token)
    if round_service.auto_close_if_past_deadline(db, hiring_round):
        db.commit()
    accepting, reason, version = apply_service.availability(db, hiring_round)
    if not accepting:  # checked again on submit, so an old open tab can't sneak in
        return _unavailable(request, hiring_round, reason)

    form_data = await request.form()
    if form_data.get("website"):  # the hidden honeypot box: only bots fill it in
        return _thanks(request, hiring_round)

    questions = forms.ordered_questions(version)
    clean, errors = apply_service.validate_answers(questions, form_data)
    consent_error = None if form_data.get("consent") else "Please agree to continue."
    if errors or consent_error:
        return render_apply_page(
            request, hiring_round, version,
            values=apply_service.typed_values(questions, form_data), errors=errors,
            consent_error=consent_error, consent_checked=bool(form_data.get("consent")),
            status_code=400,
        )

    result = None
    try:
        result = application_service.submit_application(db, hiring_round, version, clean, questions=questions)
        db.commit()
    except application_service.AlreadyApplied:
        return _already_applied(request, hiring_round)
    except IntegrityError:  # two submissions at the same moment
        db.rollback()
        _discard_files(result)
        return _already_applied(request, hiring_round)
    except storage.StorageError:
        db.rollback()
        return render_apply_page(
            request, hiring_round, version,
            values=apply_service.typed_values(questions, form_data), consent_checked=True,
            general_error="We couldn't upload your files just now. Please choose them again and resubmit in a minute.",
            status_code=503,
        )
    except Exception:
        db.rollback()
        _discard_files(result)
        raise

    full_name = apply_service.answer_for(clean, questions, SystemField.FULL_NAME) or ""
    return _thanks(request, hiring_round, first_name=full_name.split()[0] if full_name else "",
                   email=apply_service.answer_for(clean, questions, SystemField.EMAIL))