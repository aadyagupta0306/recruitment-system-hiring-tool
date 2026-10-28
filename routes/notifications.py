from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from database.connection import get_db
from models import Notification, User
from routes.deps import current_user
from services import notifications as notification_service
from templating import templates

router = APIRouter(prefix="/notifications")


@router.get("", response_class=HTMLResponse)
def notifications_page(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return templates.TemplateResponse(request, "notifications/list.html", {
        "user": user, "active": "notifications",
        "items": notification_service.list_for(db, user),
        "unread": notification_service.unread_count(db, user),
    })


@router.get("/count", response_class=HTMLResponse)
def unread_badge(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The little red number in the sidebar. The sidebar asks for it every minute."""
    count = notification_service.unread_count(db, user)
    if not count:
        return HTMLResponse("")
    label = "9+" if count > 9 else str(count)
    return HTMLResponse(f'<span class="rounded-full bg-bad px-2 py-0.5 text-xs font-semibold text-white">{label}</span>')


@router.get("/{notification_id}/open")
def open_notification(notification_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    notification = db.get(Notification, notification_id)
    if notification is None or not notification_service.mark_read(db, notification, user):
        raise HTTPException(status_code=404, detail="Notification not found")
    db.commit()
    return RedirectResponse(notification.link or "/notifications", status_code=303)


@router.post("/read-all")
def read_all(db: Session = Depends(get_db), user: User = Depends(current_user)):
    notification_service.mark_all_read(db, user)
    db.commit()
    return RedirectResponse("/notifications", status_code=303)