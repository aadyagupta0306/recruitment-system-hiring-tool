from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import Application, Offer, User
from routes.deps import current_user, flash
from services import offers as offer_service
from services.offers import OfferError, OfferInput, OfferValidationError
from templating import templates
from starlette.datastructures import UploadFile

from services.storage import StorageError

router = APIRouter()

DONE = {
    "submit": "Sent to the Hiring Director for approval.",
    "approve": "Offer approved. It can now be sent.",
    "back-to-draft": "Moved back to draft.",
    "send": "Offer marked as sent and the email is queued. Until emails start in Phase 7, copy the text below and send it from info@.",
    "accept": "Offer accepted. They are now Hired! 🎉",
    "decline": "Offer marked as declined.",
    "withdraw": "Offer withdrawn.",
}


# ---------- Helpers ----------

def _get_offer(db: Session, offer_id: int) -> Offer:
    offer = db.get(Offer, offer_id)
    if offer is None:
        raise HTTPException(status_code=404, detail="Offer not found")
    return offer


def _back(application_id: int) -> RedirectResponse:
    return RedirectResponse(f"/applications/{application_id}#offer", status_code=303)


def _edit_page(request: Request, user: User, offer: Offer, data: OfferInput, errors=None, status_code=200):
    return templates.TemplateResponse(request, "offers/edit.html", {
        "user": user, "active": "candidates", "offer": offer, "application": offer.application,
        "data": data, "errors": errors or {},
    }, status_code=status_code)


def _run(action: str, db: Session, offer: Offer, user: User, note: str) -> None:
    if action == "submit":
        offer_service.submit(db, offer, user)
    elif action == "approve":
        offer_service.approve(db, offer, user)
    elif action == "back-to-draft":
        offer_service.back_to_draft(db, offer, user)
    elif action == "send":
        offer_service.send(db, offer, user)
    elif action == "accept":
        offer_service.respond(db, offer, user, accepted=True, note=note)
    elif action == "decline":
        offer_service.respond(db, offer, user, accepted=False, note=note)
    elif action == "withdraw":
        offer_service.withdraw(db, offer, user, note)


# ---------- Select ----------

@router.post("/applications/{application_id}/select")
def select_candidate(application_id: int, request: Request, note: str = Form(""),
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    try:
        offer_service.select_candidate(db, application, user, note)
    except OfferError as exc:
        flash(request, str(exc), "error")
        return _back(application.id)
    db.commit()
    flash(request, f"{application.candidate.full_name} selected. Now fill in the offer details.")
    return _back(application.id)


# ---------- Edit the offer details ----------

@router.get("/offers/{offer_id}/edit", response_class=HTMLResponse)
def edit_offer(offer_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    offer = _get_offer(db, offer_id)
    if offer.status not in offer_service.EDITABLE:
        flash(request, "This offer cannot be edited now.", "error")
        return _back(offer.application_id)
    return _edit_page(request, user, offer, OfferInput.from_offer(offer))


@router.post("/offers/{offer_id}/edit")
async def save_offer(offer_id: int, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    offer = _get_offer(db, offer_id)
    form = await request.form()
    data = OfferInput.from_form(form)
    upload = form.get("contract_pdf")
    upload = upload if isinstance(upload, UploadFile) and upload.filename else None
    try:
        offer_service.save_terms(db, offer, user, data, contract_pdf=upload,
                                 remove_contract=form.get("remove_contract") == "on")
    except OfferValidationError as exc:
        return _edit_page(request, user, offer, data, exc.errors, status_code=400)
    except OfferError as exc:
        flash(request, str(exc), "error")
        return _back(offer.application_id)
    except StorageError:
        return _edit_page(request, user, offer, data,
                          {"contract_pdf": "File storage is unavailable right now. Try again in a minute."},
                          status_code=502)
    db.commit()
    flash(request, "Offer details saved.")
    return _back(offer.application_id)

# ---------- Everything else (approve, send, accept…) ----------

@router.post("/offers/{offer_id}/{action}")
def offer_action(offer_id: int, action: str, request: Request, note: str = Form(""), back: str = Form(""),
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    if action not in DONE:
        raise HTTPException(status_code=404, detail="Unknown action")
    offer = _get_offer(db, offer_id)
    to_approvals = back == "/approvals?tab=offers"  # only ever our own page
    try:
        _run(action, db, offer, user, note)
    except OfferError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(back, status_code=303) if to_approvals else _back(offer.application_id)
    db.commit()
    flash(request, DONE[action])
    return RedirectResponse(back, status_code=303) if to_approvals else _back(offer.application_id)