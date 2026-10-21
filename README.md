# BEING. Recruitment Management System

Internal recruitment tool for BEING. — roles, application forms, candidates,
trial tasks, interviews, offers and reporting.

## Tech stack
Python · Streamlit · SQLAlchemy · Alembic · Supabase (PostgreSQL) · pytest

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
streamlit run app.py
```

## Test
```
pytest
```

## Status
- [x] Phase 0 — Project setup and database connection
- [ ] Phase 1 — Database foundation