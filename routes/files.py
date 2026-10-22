from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import StoredFile, User
from routes.deps import current_user
from services import storage
from services.audit import record

router = APIRouter()


@router.get("/files/{file_id}")
def open_file(file_id: int, request: Request,
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Founders only: redirect to a link that works for 5 minutes."""
    stored = db.get(StoredFile, file_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="File not found")
    try:
        url = storage.get_store().signed_url(stored.path, expires_in=300)
    except storage.StorageError:
        raise HTTPException(status_code=502, detail="File storage is unavailable. Try again shortly.") from None
    record(db, actor=user, action="file.opened", entity_type="stored_file", entity_id=stored.id,
           note=stored.original_filename)
    db.commit()
    return RedirectResponse(url, status_code=303)