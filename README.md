# BEING. RMS: Recruitment Management System

A full hiring system built for **BEING.**, a four-founder creative agency, to replace
spreadsheets, scattered emails and manual calendar invites with one place to run hiring,
from the first application to the signed offer.

![Dashboard](static/guide/dashboard.png)

## The problem
Hiring at a small agency was spread across Google Forms, WhatsApp, Gmail and Calendar.
Candidates slipped through, emails went out late or inconsistently, and there was no single
view of who was where. The goal was a system that non-technical founders could use every day,
with sensitive steps (rejections, offers) still going through one Hiring Director.

## What it does
- **Job roles and application forms.** A form builder with versioning, shareable public links, a mobile-friendly apply page and CV uploads.
- **Pipeline.** Each role has hiring rounds and stages. Founders review, add notes, and move, hold or withdraw candidates.
- **Trial tasks.** Task briefs (PDF or written), a candidate task portal with automatic deadlines, extension requests, reminders and submissions.
- **Interviews.** Candidates pick their own slot. A Google Calendar event with a Meet link is created automatically, and reschedule requests are handled in the system.
- **Decisions and offers.** Reject, talent pool or offer, with contract PDFs and reasons tracked for reporting.
- **Approval flow.** Founders act, and the Hiring Director approves rejections, talent pool emails, offers, new task briefs and deadline extensions.
- **Automatic emails.** Editable templates with placeholders like `[First name]`, sent through Gmail by a background job runner, with an outbox, retries and duplicate protection.
- **Privacy.** Candidate consent, plus a "delete everything about this person" action that removes their data, files, emails and calendar invites.
- **Built-in guide.** A 14-section help centre inside the app, with context-aware "Help for this page" links and screenshots generated automatically.

| Candidate pipeline | Interview booking (candidate view) |
|---|---|
| ![Pipeline](static/guide/pipeline.png) | ![Interview portal](static/guide/interview-portal.png) |

| Approvals | Email templates |
|---|---|
| ![Approvals](static/guide/approvals-emails.png) | ![Email template](static/guide/email-template-edit.png) |

## Tech stack
| Layer | Tools |
|---|---|
| Backend | Python, FastAPI, SQLAlchemy, Alembic |
| Frontend | Server-rendered Jinja templates, HTMX, Tailwind CSS v4 |
| Database and storage | PostgreSQL (Supabase), Supabase Storage |
| Integrations | Google OAuth sign-in, Gmail API, Google Calendar API (Meet links) |
| Hosting | Render (web service + in-process background job runner) |
| Testing | pytest, Playwright (screenshots) |

## Engineering highlights
- **Background job runner.** It sends emails, reminders and deadline checks from a scheduled-jobs table, with dedupe keys so nothing is sent twice, even on retries or double clicks.
- **Approval-aware outbox.** Every email is either queued or held for approval, depending on its template, and can be edited before it's approved.
- **Safe environments.** Separate test and demo databases are switched by environment variables, with guards so tests and the demo can never touch production.
- **Test suite.** 350+ tests, including an end-to-end "full system" test that hires across 3 roles and 6 candidates and prints a 110-check scorecard.
- **Self-documenting UI.** A Playwright script logs into a seeded demo, takes about 65 screenshots and feeds them straight into the in-app guide.
- **Ops scripts.** One-command database backups and a guarded "fresh start" that wipes test data while keeping users, settings and templates.

## Run it locally (demo mode)
Demo mode uses its own local database filled with fake candidates, so no real data or Google account is needed to look around.

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python scripts/demo.py load     # creates and fills the demo database (needs local PostgreSQL)
python scripts/demo.py run      # open http://127.0.0.1:8000
```

Run the tests:
```bash
pytest
pytest tests/test_full_system.py -s   # end-to-end run with scorecard
```

## Project structure
```
main.py            app entry, job runner start-up
routes/            pages and actions (roles, applications, tasks, interviews, approvals, guide…)
services/          business logic (emails, interviews, decisions, deletion, guide…)
models/            SQLAlchemy models and enums
templates/         Jinja pages, public candidate pages, in-app guide
alembic/           database migrations
scripts/           demo, screenshots, backup, fresh start
tests/             pytest suite
```

---
Built for BEING. as an internal tool. Shared here as a portfolio project.