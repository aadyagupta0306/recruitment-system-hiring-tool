from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.connection import get_db
from models import EmailMessage, User
from models.enums import EmailStatus
from routes.deps import current_user, flash, pop_flash
from services import approvals, mailer
from services.mailer import MailError
from templating import templates

router = APIRouter(prefix="/approvals")


# ---------- Helpers ----------

def _back(tab: str = "emails") -> RedirectResponse:
    return RedirectResponse(f"/approvals?tab={tab}", status_code=303)


def _get_email(db: Session, email_id: int) -> EmailMessage:
    email = db.get(EmailMessage, email_id)
    if email is None:
        raise HTTPException(status_code=404, detail="Email not found")
    return email


# ---------- Pages ----------

@router.get("", response_class=HTMLResponse)
def approvals_page(request: Request, tab: str = "emails", db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    lists = approvals.all_lists(db)
    if tab not in lists:
        tab = "emails"
    return templates.TemplateResponse(request, "approvals/list.html", {
        "user": user, "active": "approvals", "tab": tab, "tabs": approvals.TABS,
        "counts": {key: len(items) for key, items in lists.items()}, "items": lists[tab],
        "message": pop_flash(request),
    })


@router.get("/count", response_class=HTMLResponse)
def approvals_badge(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The red number next to Approvals in the sidebar."""
    count = approvals.total(db)
    if not count:
        return HTMLResponse("")
    label = "9+" if count > 9 else str(count)
    return HTMLResponse(f'<span class="rounded-full bg-bad px-2 py-0.5 text-xs font-semibold text-white">{label}</span>')


# ---------- Emails ----------

@router.post("/emails/approve")
async def approve_emails(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    form = await request.form()
    if form.get("all") == "1":
        chosen = approvals.emails(db)
    else:
        ids = [int(v) for v in form.getlist("email_ids") if isinstance(v, str) and v.isdigit()]
        chosen = list(db.scalars(select(EmailMessage).where(EmailMessage.id.in_(ids)))) if ids else []
    if not chosen:
        flash(request, "Tick at least one email to approve.", "error")
        return _back()
    try:
        count = mailer.approve(db, chosen, user)
    except MailError as exc:
        flash(request, str(exc), "error")
        return _back()
    db.commit()
    flash(request, f"Approved {count} email{'s' if count != 1 else ''}. They will go out within a minute.")
    return _back()


@router.get("/emails/{email_id}", response_class=HTMLResponse)
def email_page(email_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return templates.TemplateResponse(request, "approvals/email.html", {
        "user": user, "active": "approvals", "email": _get_email(db, email_id), "message": pop_flash(request),
    })


@router.post("/emails/{email_id}")
def save_email(email_id: int, request: Request, subject: str = Form(""), body: str = Form(""),
               action: str = Form("save"), db: Session = Depends(get_db), user: User = Depends(current_user)):
    email = _get_email(db, email_id)
    try:
        mailer.update_text(db, email, user, subject, body)
        if action == "approve":
            mailer.approve(db, [email], user)
    except MailError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/approvals/emails/{email.id}", status_code=303)
    db.commit()
    if action == "approve":
        flash(request, "Saved and approved. It will go out within a minute.")
        return _back()
    flash(request, "Changes saved. Approve it when you're happy.")
    return RedirectResponse(f"/approvals/emails/{email.id}", status_code=303)


@router.post("/emails/{email_id}/cancel")
def cancel_email(email_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    email = _get_email(db, email_id)
    if not user.is_hiring_director:
        flash(request, "Only the Hiring Director can do this.", "error")
        return _back()
    try:
        mailer.cancel(db, email, user)
    except MailError as exc:
        flash(request, str(exc), "error")
        return _back()
    db.commit()
    flash(request, "That email won't be sent.")
    return _back()