"""Putting an email in the outbox: picks the right template (role → all roles → built-in wording),
fills in the placeholders, and decides whether it needs approval."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from models import EmailMessage, EmailTemplate, User
from models.enums import EmailStatus
from services.email_templates import TemplateError, render


def template_for(db: Session, key: str, role_id: int | None):
    """The role's own active template if it has one, otherwise the active 'all roles' one, else None."""
    active = EmailTemplate.is_active.is_(True)
    if role_id is not None:
        role_template = db.scalar(select(EmailTemplate).where(EmailTemplate.key == key,
                                                              EmailTemplate.job_role_id == role_id, active))
        if role_template is not None:
            return role_template
    return db.scalar(select(EmailTemplate).where(EmailTemplate.key == key, EmailTemplate.job_role_id.is_(None), active))


def queue(db: Session, *, application, key: str, subject: str, body: str, values: dict, idempotency_key: str,
          actor: User | None = None, to: str | None = None, needs_approval: bool = False,
          attachment_file_ids: list[int] | None = None, skip_if_exists: bool = False) -> EmailMessage | None:
    """Queue one email. `subject` and `body` are the built-in wording, used when no custom template is set
    (or a custom one uses a placeholder this email doesn't have)."""
    if skip_if_exists and db.scalar(select(EmailMessage.id).where(EmailMessage.idempotency_key == idempotency_key)):
        return None
    role_id = application.hiring_round.job_role_id if application is not None else None
    template = template_for(db, key, role_id)
    try:
        subject_text = render(template.subject if template else subject, values)
        body_text = render(template.body if template else body, values)
    except TemplateError:
        template = None
        subject_text, body_text = render(subject, values), render(body, values)

    approval = template.requires_approval if template is not None else needs_approval
    email = EmailMessage(
        application=application, template=template, template_key=key,
        to_email=to or application.candidate.email, subject=subject_text, body=body_text,
        status=EmailStatus.AWAITING_APPROVAL if approval else EmailStatus.APPROVED,
        requires_approval=approval, idempotency_key=idempotency_key,
        created_by_id=actor.id if actor else None, attachment_file_ids=attachment_file_ids,
    )
    db.add(email)
    return email