# BEING. Recruitment Management System

Internal recruitment tool for BEING. — roles, application forms, candidates,
trial tasks, interviews, offers and reporting.

## Tech stack
Python · FastAPI · Jinja2 + HTMX · SQLAlchemy · Alembic · Supabase (PostgreSQL) · pytest · Render

## Setup (Windows)
1. Clone the repo and open the folder in VS Code.
2. Create and activate a virtual environment:
```
   python -m venv .venv
   .venv\Scripts\activate
```
3. Install dependencies:
```
   pip install -r requirements.txt
```
4. Copy `.env.example` to `.env` and fill in the Supabase **Session pooler**
   connection string (prefix `postgresql+psycopg://`).

## Run
```
uvicorn main:app --reload```

## Test
```
pytest
```

## Deployment
Hosted on Render (Singapore). Every push to `main` deploys automatically —
run `pytest` before pushing. Secrets live in Render → Environment, never in Git.

## Status
- [x] Phase 0 — Project setup and database connection
- [x] Phase 1 — Database foundation
- [x] Phase 2 — Login, roles, hiring rounds, workflows, settings, Render deploy
- [x] Phase 3 — Application form builder, public form, file storage, saving applications
- [x] Phase 4 — Candidates list, pipeline board, decisions, profiles, dashboard and notifications
- [x] Phase 5 — Trial tasks: brief library (written or PDF), sending, candidate page, one extension, Trial tasks overview
- [x] Phase 6 — Interviews (slots or set time, candidate booking page, Google Calendar + Meet), feedback, selection, offers with approval, contracts
- [x] Phase 7 — Emails, approvals, scheduled reminders
