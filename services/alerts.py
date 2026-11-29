"""Short internal alert emails to info@ (an interview time is set, someone is hired)."""
from sqlalchemy.orm import Session

import config
from services import mailer, outbox
from services.clock import IST


def _rms_link(application) -> str:
    return f"{config.PUBLIC_BASE_URL}/applications/{application.id}"


def _send_to_info(db: Session, application, key: str, subject: str, lines: list[str], idempotency_key: str) -> None:
    body = "\n".join([*lines, "", f"Open in the RMS: {_rms_link(application)}"])
    outbox.queue(db, application=application, key=key, subject=subject, body=body, values={},
                 to=mailer._from_address(db), idempotency_key=idempotency_key, skip_if_exists=True)


def interview_set(db: Session, interview) -> None:
    application = interview.application
    when = interview.scheduled_start.astimezone(IST).strftime("%a %d %b, %I:%M %p")
    panel = ", ".join(p.user.full_name for p in interview.participants if p.user) or "—"
    _send_to_info(db, application, "alert_interview",
                  f"Interview set: {application.candidate.full_name} · {when}",
                  [f"{application.candidate.full_name} · {application.hiring_round.job_role.title}",
                   f"{interview.title} · {when} (India time) · {interview.duration_minutes} min",
                   f"Panel: {panel}",
                   f"Meeting link: {interview.meeting_link or 'not added yet'}"],
                  idempotency_key=f"alert_interview:{interview.id}:{interview.scheduled_start:%Y%m%d%H%M}")


def hired(db: Session, offer) -> None:
    application = offer.application
    contract = offer.contract
    _send_to_info(db, application, "alert_hired",
                  f"Hired: {application.candidate.full_name} · {application.hiring_round.job_role.title} 🎉",
                  [f"{application.candidate.full_name} accepted the offer.",
                   f"Pay: {offer.compensation or '—'}",
                   f"Start date: {offer.start_date:%d %B %Y}" if offer.start_date else "Start date: —",
                   "Contract: " + ("sent with the offer, waiting for the signed copy"
                                   if contract is not None and contract.sent_for_signature_at else "still to prepare")],
                  idempotency_key=f"alert_hired:offer:{offer.id}")