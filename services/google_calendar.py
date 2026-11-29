"""The info@ Google Calendar: connecting it once, then creating, moving and deleting interview events.

Talks to Google directly over HTTPS. The long-lived key Google gives us is stored encrypted.
"""
import base64
import hashlib
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from models import Integration, User
from services.audit import record
from services.clock import IST, now_utc

NAME = "google_calendar"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
SCOPES = f"openid email {CALENDAR_SCOPE} {GMAIL_SCOPE}"


class CalendarError(Exception):
    """Google Calendar couldn't be reached or refused the request."""


# ---------- Encryption of the stored key ----------

def _fernet() -> Fernet:
    # Derived from the Google client secret, which is the same locally and on Render
    digest = hashlib.sha256(f"being-rms-calendar:{config.GOOGLE_CLIENT_SECRET}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


# ---------- The stored connection ----------

def connection(db: Session) -> Integration | None:
    return db.scalar(select(Integration).where(Integration.name == NAME))


def record_error(db: Session, message: str) -> None:
    conn = connection(db)
    if conn is not None:
        conn.last_error = message[:1000]
        conn.last_error_at = now_utc()


# ---------- Connecting (one time, as info@) ----------

def auth_url(redirect_uri: str, state: str) -> str:
    return AUTH_URL + "?" + urlencode({
        "client_id": config.GOOGLE_CLIENT_ID, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": SCOPES, "access_type": "offline", "prompt": "consent", "state": state,
        "login_hint": config.ALLOWED_LOGIN_EMAIL or "",
    })


def _post(url: str, data: dict) -> dict:
    try:
        response = httpx.post(url, data=data, timeout=20)
    except httpx.HTTPError as exc:
        raise CalendarError(f"Could not reach Google: {exc}") from exc
    if response.status_code >= 400:
        raise CalendarError(f"Google refused the request ({response.status_code}).")
    return response.json()


def finish_connect(db: Session, *, code: str, redirect_uri: str, actor: User) -> Integration:
    tokens = _post(TOKEN_URL, {"client_id": config.GOOGLE_CLIENT_ID, "client_secret": config.GOOGLE_CLIENT_SECRET,
                               "code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri})
    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        raise CalendarError("Google did not give a long-lived key. Please try connecting again.")
    if CALENDAR_SCOPE not in tokens.get("scope", ""):
        raise CalendarError("Calendar access was not allowed. Try again and tick the box for calendar events.")
    if GMAIL_SCOPE not in tokens.get("scope", ""):
        raise CalendarError("Sending email was not allowed. Try again and tick the box for sending email.")
    try:
        info = httpx.get(USERINFO_URL, headers={"Authorization": f"Bearer {tokens['access_token']}"}, timeout=20).json()
    except httpx.HTTPError as exc:
        raise CalendarError(f"Could not reach Google: {exc}") from exc
    email = (info.get("email") or "").lower()
    allowed = (config.ALLOWED_LOGIN_EMAIL or "").lower()
    if allowed and email != allowed:
        raise CalendarError(f"Connect using {allowed}, not {email or 'that account'}.")

    conn = connection(db) or Integration(name=NAME)
    conn.account_email = email
    conn.secret = encrypt(refresh_token)
    conn.connected_by_id = actor.id
    conn.connected_at = now_utc()
    conn.last_error = None
    conn.last_error_at = None
    db.add(conn)
    db.flush()
    record(db, actor=actor, action="calendar.connected", entity_type="integration", entity_id=conn.id, note=email)
    return conn


def disconnect(db: Session, actor: User) -> None:
    conn = connection(db)
    if conn is None:
        return
    try:  # tell Google to cancel the key too (best effort)
        httpx.post(REVOKE_URL, data={"token": decrypt(conn.secret)}, timeout=10)
    except (httpx.HTTPError, InvalidToken):
        pass
    record(db, actor=actor, action="calendar.disconnected", entity_type="integration", entity_id=conn.id)
    db.delete(conn)
    db.flush()


# ---------- Talking to the calendar ----------

_token_cache: dict[str, tuple[str, float]] = {}


def _when(moment: datetime) -> dict:
    return {"dateTime": moment.astimezone(IST).isoformat(), "timeZone": "Asia/Kolkata"}


class GoogleCalendar:
    def __init__(self, refresh_token: str):
        self.refresh_token = refresh_token

    def _access_token(self) -> str:
        cached = _token_cache.get(self.refresh_token)
        if cached and cached[1] > time.time() + 60:
            return cached[0]
        data = _post(TOKEN_URL, {"client_id": config.GOOGLE_CLIENT_ID, "client_secret": config.GOOGLE_CLIENT_SECRET,
                                 "refresh_token": self.refresh_token, "grant_type": "refresh_token"})
        _token_cache[self.refresh_token] = (data["access_token"], time.time() + int(data.get("expires_in", 3600)))
        return data["access_token"]

    def _call(self, method: str, url: str, *, params=None, json=None, missing_ok=False) -> dict:
        try:
            response = httpx.request(method, url, params=params, json=json, timeout=20,
                                     headers={"Authorization": f"Bearer {self._access_token()}"})
        except httpx.HTTPError as exc:
            raise CalendarError(f"Could not reach Google Calendar: {exc}") from exc
        if missing_ok and response.status_code in (404, 410):
            return {}
        if response.status_code >= 400:
            raise CalendarError(f"Google Calendar refused the request ({response.status_code}): {response.text[:200]}")
        return response.json() if response.content else {}

    def create_event(self, *, summary: str, description: str, start: datetime, end: datetime,
                     attendee: str | None, meet: bool, location: str | None = None) -> tuple[str, str | None]:
        """Returns (event id, Meet link or None). Google emails the invite to the attendee."""
        body = {"summary": summary, "description": description, "start": _when(start), "end": _when(end),
                "guestsCanInviteOthers": False, "guestsCanModify": False}
        if attendee:
            body["attendees"] = [{"email": attendee}]
        if location:
            body["location"] = location
        if meet:
            body["conferenceData"] = {"createRequest": {"requestId": uuid.uuid4().hex,
                                                        "conferenceSolutionKey": {"type": "hangoutsMeet"}}}
        event = self._call("POST", EVENTS_URL, params={"conferenceDataVersion": 1, "sendUpdates": "all"}, json=body)
        link = event.get("hangoutLink") or next(
            (p.get("uri") for p in event.get("conferenceData", {}).get("entryPoints", [])
             if p.get("entryPointType") == "video"), None)
        return event["id"], link

    def update_time(self, event_id: str, start: datetime, end: datetime) -> None:
        self._call("PATCH", f"{EVENTS_URL}/{event_id}", params={"sendUpdates": "all"},
                   json={"start": _when(start), "end": _when(end)})

    def update_details(self, event_id: str, *, description: str, location: str | None) -> None:
        self._call("PATCH", f"{EVENTS_URL}/{event_id}", params={"sendUpdates": "all"},
                   json={"description": description, "location": location or ""})

    def delete_event(self, event_id: str) -> None:
        self._call("DELETE", f"{EVENTS_URL}/{event_id}", params={"sendUpdates": "all"}, missing_ok=True)
        
    def send_raw(self, raw: str) -> str:
        """Send one email (already built as base64 text) from the connected account. Returns Gmail's message id."""
        return self._call("POST", GMAIL_SEND_URL, json={"raw": raw}).get("id", "")


# ---------- Which calendar to use (tests swap in a fake) ----------

_UNSET = object()
_override = _UNSET


def set_override(calendar) -> None:
    """Tests use this so they never touch the real calendar. None = 'not connected'."""
    global _override
    _override = calendar


def clear_override() -> None:
    global _override
    _override = _UNSET


def client_for(db: Session):
    """The connected calendar, or None if it isn't connected."""
    if _override is not _UNSET:
        return _override
    conn = connection(db)
    if conn is None or not conn.secret:
        return None
    try:
        return GoogleCalendar(decrypt(conn.secret))
    except InvalidToken:
        record_error(db, "The stored calendar key can't be read. Reconnect the calendar in Settings.")
        return None


def check_connection(db: Session) -> None:
    """Creates and immediately deletes a 5-minute test event (no guests, so no emails)."""
    calendar = client_for(db)
    if calendar is None:
        raise CalendarError("The calendar is not connected.")
    start = now_utc() + timedelta(days=1)
    event_id, _ = calendar.create_event(summary="RMS connection check (safe to delete)",
                                        description="Created and deleted automatically by the BEING. RMS.",
                                        start=start, end=start + timedelta(minutes=5), attendee=None, meet=False)
    calendar.delete_event(event_id)