from pathlib import Path

from fastapi.templating import Jinja2Templates

from services import guide
from services.clock import IST

templates = Jinja2Templates(directory=Path(__file__).resolve().parent / "templates")


def ist_date(value, fmt="%d %b %Y"):
    """Show a stored UTC time as an India date, e.g. 15 Nov 2026."""
    if value is None:
        return "—"
    return value.astimezone(IST).strftime(fmt).lstrip("0")


templates.env.filters["ist_date"] = ist_date
templates.env.globals["help_for"] = guide.help_for  # the "? Help for this page" link