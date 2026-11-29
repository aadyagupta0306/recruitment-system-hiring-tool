from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import User
from routes.deps import current_user, flash, pop_flash
from services import email_catalog as catalog
from services.email_templates import TemplateError
from templating import templates

router = APIRouter(prefix="/settings/emails")


# ---------- Helpers ----------

def _kind(key: str) -> catalog.EmailKind:
    kind = catalog.KIND_BY_KEY.get(key)
    if kind is None:
        raise HTTPException(status_code=404, detail="Unknown email")
    return kind


def _from_form(kind, subject: str, body: str):
    """Plain words from the form -> stored form, plus a friendly error if a word isn't allowed here."""
    subject, bad_subject = catalog.from_friendly(kind, subject)
    body, bad_body = catalog.from_friendly(kind, body)
    bad = sorted(set(bad_subject + bad_body))
    errors = {}
    if bad:
        errors["placeholders"] = ("This email can't include " + ", ".join(f"[{word}]" for word in bad)
                                  + ". Use the buttons under the box to add details.")
    return subject, body, errors


def _edit_page(request: Request, user: User, kind, values: dict, errors=None, status_code=200):
    return templates.TemplateResponse(request, "settings/email_edit.html", {
        "user": user, "active": "settings", "kind": kind, "values": values, "errors": errors or {},
        "labels": catalog.labels_for(kind), "message": pop_flash(request),
    }, status_code=status_code)


# ---------- Pages ----------

@router.get("", response_class=HTMLResponse)
def email_list(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return templates.TemplateResponse(request, "settings/emails.html", {
        "user": user, "active": "settings", "lines": catalog.overview(db),
    })


@router.get("/{key}", response_class=HTMLResponse)
def edit_email(key: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    kind = _kind(key)
    values = catalog.current(db, kind, None)
    values = {**values, "subject": catalog.to_friendly(values["subject"]), "body": catalog.to_friendly(values["body"])}
    return _edit_page(request, user, kind, values)


@router.post("/{key}/preview", response_class=HTMLResponse)
def preview_email(key: str, request: Request, subject: str = Form(""), body: str = Form(""),
                  user: User = Depends(current_user)):
    kind = _kind(key)
    subject, body, errors = _from_form(kind, subject, body)
    errors = errors or catalog.check(kind, subject, body)
    subject_text = body_text = None
    if not errors:
        try:
            subject_text, body_text = catalog.preview(kind, subject, body)
        except TemplateError as exc:
            errors["placeholders"] = str(exc)
    return templates.TemplateResponse(request, "settings/_email_preview.html", {
        "subject": subject_text, "body": body_text, "errors": errors,
    })


@router.post("/{key}")
def save_email(key: str, request: Request, subject: str = Form(""), body: str = Form(""),
               needs_approval: str = Form(""), db: Session = Depends(get_db), user: User = Depends(current_user)):
    kind = _kind(key)
    stored_subject, stored_body, errors = _from_form(kind, subject, body)
    form_values = {"subject": subject, "body": body, "needs_approval": needs_approval == "on", "source": "editing"}
    if errors:
        return _edit_page(request, user, kind, form_values, errors, status_code=400)
    try:
        catalog.save(db, kind, user, role_id=None, subject=stored_subject, body=stored_body,
                     needs_approval=needs_approval == "on")
    except catalog.TemplateSaveError as exc:
        return _edit_page(request, user, kind, form_values, exc.errors, status_code=400)
    db.commit()
    flash(request, "Saved. New emails of this type will use your wording.")
    return RedirectResponse(f"/settings/emails/{key}", status_code=303)


@router.post("/{key}/reset")
def reset_email(key: str, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    kind = _kind(key)
    try:
        catalog.reset(db, kind, user, role_id=None)
    except catalog.TemplateSaveError as exc:
        flash(request, exc.errors.get("form", "Could not reset."), "error")
    else:
        db.commit()
        flash(request, "Back to the original wording.")
    return RedirectResponse(f"/settings/emails/{key}", status_code=303)