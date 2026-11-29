from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import EmailMessage, User
from routes.deps import current_user, flash, pop_flash
from services import google_calendar as google
from services import mailer
from services import app_settings, jobs
from services.mailer import MailError

from templating import templates

router = APIRouter(prefix="/emails")


# ---------- Helpers ----------

def _get(db: Session, email_id: int) -> EmailMessage:
    email = db.get(EmailMessage, email_id)
    if email is None:
        raise HTTPException(status_code=404, detail="Email not found")
    return email


def _to_list(tab: str = "queued") -> RedirectResponse:
    return RedirectResponse(f"/emails?tab={tab}", status_code=303)


# ---------- Pages ----------

@router.get("", response_class=HTMLResponse)
def email_list(request: Request, tab: str = "queued", db: Session = Depends(get_db), user: User = Depends(current_user)):
    if tab not in mailer.TAB_STATUS:
        tab = "queued"
    return templates.TemplateResponse(request, "emails/list.html", {
        "user": user, "active": "emails", "tab": tab, "tabs": mailer.TABS, "counts": mailer.counts(db),
        "emails": mailer.list_emails(db, tab), "state": mailer.sending_state(db),
        "connected": google.connection(db) is not None, "message": pop_flash(request),
        "runner": app_settings.get(db, jobs.RUNNER_KEY),
    })


@router.get("/{email_id}", response_class=HTMLResponse)
def email_page(email_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return templates.TemplateResponse(request, "emails/detail.html", {
        "user": user, "active": "emails", "email": _get(db, email_id), "message": pop_flash(request),
    })


# ---------- Sending ----------

@router.post("/send-now")
def send_now(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    result = mailer.send_due(db)
    db.commit()
    if result.stopped:
        flash(request, result.stopped, "error")
    elif result.failed:
        flash(request, f"Sent {result.sent}. {result.failed} could not be sent yet and will be retried.", "error")
    else:
        flash(request, f"Sent {result.sent} email{'s' if result.sent != 1 else ''}.")
    return _to_list()

@router.post("/run-jobs")
def run_jobs(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    result = jobs.run_once(db)
    note = f" ({result.emails_note})" if result.emails_note else ""
    flash(request, f"Jobs done: {result.jobs_done}, failed: {result.jobs_failed}, missed deadlines marked: "
                   f"{result.missed_marked}, emails sent: {result.emails_sent}{note}.")
    return _to_list()


@router.post("/test")
def send_test(request: Request, to: str = Form(""), db: Session = Depends(get_db), user: User = Depends(current_user)):
    try:
        mailer.send_test(db, user, to)
    except MailError as exc:
        flash(request, str(exc), "error")
        return _to_list()
    except google.CalendarError as exc:
        google.record_error(db, str(exc))
        db.commit()
        flash(request, f"Gmail refused: {exc} If this mentions permissions, reconnect the Google account in Settings.", "error")
        return _to_list()
    db.commit()
    flash(request, f"Test email sent to {to.strip()}. Check that inbox (and spam).")
    return _to_list()


@router.post("/sending/on")
def sending_on(request: Request, skip_old: str = Form("1"), db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    try:
        skipped = mailer.turn_on(db, user, skip_old=skip_old == "1")
    except MailError as exc:
        flash(request, str(exc), "error")
        return _to_list()
    db.commit()
    flash(request, "Email sending is ON." + (f" {skipped} old queued email{'s were' if skipped != 1 else ' was'} skipped." if skipped else ""))
    return _to_list()


@router.post("/sending/off")
def sending_off(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    try:
        mailer.turn_off(db, user)
    except MailError as exc:
        flash(request, str(exc), "error")
        return _to_list()
    db.commit()
    flash(request, "Email sending is OFF. Emails will wait in the queue until it's switched back on.")
    return _to_list()


# ---------- Single emails ----------

@router.post("/{email_id}/retry")
def retry(email_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    email = _get(db, email_id)
    try:
        mailer.retry(db, email, user)
    except MailError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/emails/{email.id}", status_code=303)
    db.commit()
    flash(request, "Back in the queue. It will go out with the next send.")
    return RedirectResponse(f"/emails/{email.id}", status_code=303)


@router.post("/{email_id}/cancel")
def cancel(email_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    email = _get(db, email_id)
    try:
        mailer.cancel(db, email, user)
    except MailError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/emails/{email.id}", status_code=303)
    db.commit()
    flash(request, "Email cancelled. It will not be sent.")
    return RedirectResponse(f"/emails/{email.id}", status_code=303)