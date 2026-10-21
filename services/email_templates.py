"""Placeholder handling for email templates, e.g. "Hi {{candidate_name}}"."""
import re

PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")

ALLOWED_PLACEHOLDERS = {
    "candidate_name",
    "role_title",
    "round_name",
    "response_days",
    "task_title",
    "task_deadline",
    "task_link",
    "booking_link",
    "interview_time",
    "meeting_link",
    "contact_name",
    "company_name",
}


class TemplateError(ValueError):
    """Raised when a template has a bad or missing placeholder."""


def find_placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER.findall(text))


def validate_template(subject: str, body: str) -> None:
    """Check a template only uses known placeholders. Run when HR saves a template."""
    unknown = (find_placeholders(subject) | find_placeholders(body)) - ALLOWED_PLACEHOLDERS
    if unknown:
        raise TemplateError(f"Unknown placeholders: {', '.join(sorted(unknown))}")


def render(text: str, values: dict) -> str:
    """Fill in placeholders. Refuses to render if any value is missing."""
    missing = find_placeholders(text) - values.keys()
    if missing:
        raise TemplateError(f"Missing values for: {', '.join(sorted(missing))}")
    return PLACEHOLDER.sub(lambda match: str(values[match.group(1)]), text)