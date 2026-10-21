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

## Status
- [x] Phase 0 — Project setup and database connection
- [x] Phase 1 — Database foundation (31 tables, 40 tests)
- [ ] Phase 2 — Role and hiring-round management