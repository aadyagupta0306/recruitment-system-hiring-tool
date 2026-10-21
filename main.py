from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from database.connection import check_connection

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="BEING. RMS")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def database_is_up() -> bool:
    try:
        return check_connection()
    except Exception:
        return False


@app.get("/health")
def health():
    """Used by Render to check the app is alive."""
    if database_is_up():
        return {"status": "ok", "database": "connected"}
    return JSONResponse({"status": "error", "database": "unreachable"}, status_code=503)


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(
        request, "home.html", {"db_ok": database_is_up(), "active": "dashboard"}
    )