from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from database.connection import get_db
from models import StoredFile, User
from routes.deps import current_user
from services import storage
from services.audit import record

router = APIRouter()

# Types a browser can safely show inside a page. Anything else downloads instead.
INLINE_TYPES = {"application/pdf", "image/jpeg", "image/png"}


def _get_file(db: Session, file_id: int) -> StoredFile:
    stored = db.get(StoredFile, file_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="File not found")
    return stored


@router.get("/files/{file_id}")
def open_file(file_id: int, request: Request,
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Founders only: redirect to a link that works for 5 minutes (used for downloads)."""
    stored = _get_file(db, file_id)
    try:
        url = storage.get_store().signed_url(stored.path, expires_in=300)
    except storage.StorageError:
        raise HTTPException(status_code=502, detail="File storage is unavailable. Try again shortly.") from None
    record(db, actor=user, action="file.opened", entity_type="stored_file", entity_id=stored.id,
           note=stored.original_filename)
    db.commit()
    return RedirectResponse(url, status_code=303)


@router.get("/files/{file_id}/view")
def view_file(file_id: int, request: Request,
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Founders only: the file itself, served through the app so it can be shown inside the panel."""
    stored = _get_file(db, file_id)
    try:
        data = storage.get_store().get(stored.path)
    except storage.StorageError:
        raise HTTPException(status_code=502, detail="File storage is unavailable. Try again shortly.") from None
    record(db, actor=user, action="file.viewed", entity_type="stored_file", entity_id=stored.id,
           note=stored.original_filename)
    db.commit()

    disposition = "inline" if stored.content_type in INLINE_TYPES else "attachment"
    return Response(content=data, media_type=stored.content_type, headers={
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(stored.original_filename)}",
        "Cache-Control": "private, no-store",      # never kept in shared caches
        "X-Content-Type-Options": "nosniff",       # browser must trust our file type, not guess
    })