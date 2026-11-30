import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
from sqlalchemy.orm import Session

from database.connection import DEMO, get_db
from services.clock import IST, now_utc
from services import dashboard, jobs, task_board

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

import config
from database.connection import check_connection
from models import User

from routes import (
    applications, auth, briefs, calendar_settings, candidates, contracts,
    emails, files, forms, interview_portal, interviews, notifications,
    offers, pipeline, public, roles, rounds, settings, task_portal, tasks, email_settings, approvals, guide
)

from routes.deps import LoginRequired, PersonRequired, current_user
from templating import templates

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app):
    """Runs when the app starts and stops: starts the job runner if RUN_JOBS is on."""
    runner = asyncio.create_task(jobs.run_forever()) if config.RUN_JOBS else None
    yield
    if runner is not None:
        runner.cancel()

app = FastAPI(
    title="BEING. RMS",
    docs_url=None if config.IS_PRODUCTION else "/docs",
    redoc_url=None,
    openapi_url=None if config.IS_PRODUCTION else "/openapi.json",
    lifespan=lifespan
)

app.add_middleware(
    SessionMiddleware,
    secret_key=config.SESSION_SECRET,
    session_cookie="being_rms_session",
    max_age=60 * 60 * 24 * 7,  # stay signed in for 7 days
    same_site="lax",
    https_only=config.HTTPS_ONLY,
)

logging.basicConfig(level=logging.INFO)


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

app.include_router(auth.router)
app.include_router(roles.router)
app.include_router(rounds.router)
app.include_router(settings.router)
app.include_router(forms.router)
app.include_router(public.router)
app.include_router(files.router)
app.include_router(applications.router)
app.include_router(candidates.router)
app.include_router(pipeline.router)
app.include_router(notifications.router)
app.include_router(briefs.router)
app.include_router(tasks.router)
app.include_router(task_portal.router)
app.include_router(interviews.router)
app.include_router(interview_portal.router)
app.include_router(calendar_settings.router)
app.include_router(offers.router)
app.include_router(contracts.router)
app.include_router(emails.router)
app.include_router(email_settings.router)
app.include_router(approvals.router)
app.include_router(guide.router)

# Only in the demo copy (python scripts/demo.py run): sign in without Google, for the screenshot robot
if DEMO and not config.IS_PRODUCTION:
    from routes import demo
    app.include_router(demo.router)


# Not signed in -> login page. Signed in but no person picked -> "Who's working?"
@app.exception_handler(LoginRequired)
async def send_to_login(request: Request, exc: LoginRequired):
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(PersonRequired)
async def send_to_who(request: Request, exc: PersonRequired):
    return RedirectResponse("/who", status_code=303)


def database_is_up() -> bool:
    try:
        return check_connection()
    except Exception:
        return False


@app.get("/health")
def health():
    """Used by Render to check the app is alive. Public on purpose."""
    if database_is_up():
        return {"status": "ok", "database": "connected"}
    return JSONResponse({"status": "error", "database": "unreachable"}, status_code=503)


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if task_board.mark_missed(db):
        db.commit()
    today = now_utc().astimezone(IST)
    return templates.TemplateResponse(request, "home.html", {
        "active": "dashboard", "user": user, "d": dashboard.build(db),
        "today": f"{today:%A}, {today.day} {today:%B}",
    })