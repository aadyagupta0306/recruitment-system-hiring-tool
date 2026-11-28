from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from database.connection import get_db
from models import Contract, User
from routes.deps import current_user, flash
from services import contracts as contract_service
from services.contracts import ContractError
from services.storage import StorageError

router = APIRouter(prefix="/contracts")


# ---------- Helpers ----------

def _get(db: Session, contract_id: int) -> Contract:
    contract = db.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    return contract


def _back(contract: Contract) -> RedirectResponse:
    return RedirectResponse(f"/applications/{contract.offer.application_id}#contract", status_code=303)


def _done(request: Request, contract: Contract, message: str) -> RedirectResponse:
    flash(request, message)
    return _back(contract)


def _failed(request: Request, contract: Contract, message: str) -> RedirectResponse:
    flash(request, message, "error")
    return _back(contract)


# ---------- Actions ----------

@router.post("/{contract_id}/sent")
def mark_sent(contract_id: int, request: Request, note: str = Form(""),
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    contract = _get(db, contract_id)
    try:
        contract_service.mark_sent(db, contract, user, note)
    except ContractError as exc:
        return _failed(request, contract, str(exc))
    db.commit()
    return _done(request, contract, "Contract marked as sent for signature.")


@router.post("/{contract_id}/signed")
async def mark_signed(contract_id: int, request: Request,
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    contract = _get(db, contract_id)
    form = await request.form()
    upload = form.get("file")
    upload = upload if isinstance(upload, UploadFile) and upload.filename else None
    try:
        contract_service.mark_signed(db, contract, user, upload)
    except ContractError as exc:
        return _failed(request, contract, str(exc))
    except StorageError:
        db.rollback()
        return _failed(request, contract, "File storage is unavailable right now. Try again in a minute.")
    db.commit()
    return _done(request, contract, "Signed contract saved. 🎉")


@router.post("/{contract_id}/not-needed")
def not_needed(contract_id: int, request: Request, reason: str = Form(""),
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    contract = _get(db, contract_id)
    try:
        contract_service.not_needed(db, contract, user, reason)
    except ContractError as exc:
        return _failed(request, contract, str(exc))
    db.commit()
    return _done(request, contract, "Marked as not needed.")


@router.post("/{contract_id}/reopen")
def reopen(contract_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    contract = _get(db, contract_id)
    try:
        contract_service.reopen(db, contract, user)
    except ContractError as exc:
        return _failed(request, contract, str(exc))
    db.commit()
    return _done(request, contract, "Contract reopened.")


@router.post("/{contract_id}/notes")
def save_notes(contract_id: int, request: Request, notes: str = Form(""),
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    contract = _get(db, contract_id)
    try:
        contract_service.save_notes(db, contract, user, notes)
    except ContractError as exc:
        return _failed(request, contract, str(exc))
    db.commit()
    return _done(request, contract, "Notes saved.")