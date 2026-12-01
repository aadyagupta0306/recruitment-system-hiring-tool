"""A demo copy of the RMS on your laptop, full of made-up candidates. Never touches Supabase or sends email.

  python scripts/demo.py load   -> wipes the demo database and fills it with a fresh hiring season
  python scripts/demo.py run    -> opens the demo RMS at http://127.0.0.1:8000  (stop it with Ctrl+C)
"""
import os
import sys
from datetime import timedelta
from pathlib import Path

os.environ["RMS_DEMO"] = "1"             # use the local demo database
os.environ["STORAGE_BACKEND"] = "memory"  # uploaded files stay in memory, never in Supabase Storage
os.environ["RUN_JOBS"] = "false"          # no background runner, so nothing is ever sent
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# The founders in the demo: (name, is Hiring Director). Change the names if you like.
FOUNDERS = [("Ishaan", True), ("Aadya", False), ("Kush", False), ("Anushka", False)]


def make_database() -> None:
    """Create the demo database if needed, wipe it, and build all the tables."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from database.connection import DATABASE_URL, engine

    url = make_url(DATABASE_URL)
    server = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with server.connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}):
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    server.dispose()

    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


def fill(db) -> None:
    """One hiring season with candidates in every state."""
    import config
    from models import User
    from models.enums import ApplicationOutcome
    from services import decision_emails, lookups, offers, outcomes, task_board, task_portal, tasks
    from services import interviews as interview_service
    from services import interview_portal
    from services.clock import IST, now_utc
    from tests.test_full_system import PEOPLE, WORK, Person, apply, open_round
    from tests.test_interview_feedback import as_if_it_happened
    from tests.test_interviews import form, in_ist
    from tests.test_offers import terms
    from tests.test_outcomes import a_reason

    base = config.PUBLIC_BASE_URL
    def at(days, hour):
        """A nice round time, e.g. 2 days from now at 11:00 AM India time."""
        day = now_utc().astimezone(IST) + timedelta(days=days)
        return day.replace(hour=hour, minute=0).strftime("%Y-%m-%dT%H:%M")
    founders = [User(full_name=name, email=f"{name.lower()}@demo.being", is_hiring_director=director)
                for name, director in FOUNDERS]
    db.add_all(founders)
    db.flush()
    ishaan = founders[0]
    lookups.ensure_defaults(db)

    designer, designer_form, designer_brief = open_round(db, ishaan, "Graphic Designer", "intern")
    editor, editor_form, editor_brief = open_round(db, ishaan, "Video Editor", "freelancer")
    strategist, strategist_form, strategist_brief = open_round(db, ishaan, "Content Strategist", "full_time")
    for hiring_round in (designer, editor, strategist):
        hiring_round.name = "Dec 2026"
    designer_brief.title = "Instagram carousel for a coffee brand"
    editor_brief.title = "30-second reel edit"
    strategist_brief.title = "One-month content plan"

    people = {**PEOPLE,
              "new": Person("Sana Khan", "sana.test@example.com", "+91 98765 43217"),
              "slots": Person("Dev Patel", "dev.test@example.com", "+91 98765 43218"),
              "upcoming": Person("Neha Joshi", "neha.test@example.com", "+91 98765 43219"),
              "moved": Person("Rohan Gupta", "rohan.test@example.com", "+91 98765 43220")}
    where = {"hire": (designer, designer_form), "reject": (designer, designer_form),
             "missed": (designer, designer_form), "new": (designer, designer_form),
             "pool": (editor, editor_form), "extension": (editor, editor_form),
             "reschedule": (strategist, strategist_form), "slots": (strategist, strategist_form),
             "upcoming": (strategist, strategist_form), "moved": (strategist, strategist_form)}
    apps = {key: apply(db, r, v, people[key]).application for key, (r, v) in where.items()}
    apply(db, editor, editor_form, people["hire"])  # Riya applies again -> shows "Applied before"

    # Riya: task -> interview -> offer accepted -> Hired (contract still to prepare)
    assignment = tasks.send_task(db, apps["hire"], designer_brief, ishaan, base_url=base)
    task_portal.submit_work(db, assignment, uploads=[], links_text=WORK, note="Here's my carousel!")
    interview = interview_service.schedule(db, apps["hire"], ishaan,
                                           form(ishaan, mode="fixed", start=in_ist(30)), base_url=base)
    as_if_it_happened(db, interview)
    interview_service.mark_outcome(db, interview, ishaan, "completed")
    interview_service.save_feedback(db, interview, ishaan, "hire", "Great eye for typography.")
    offer = offers.select_candidate(db, apps["hire"], ishaan)
    offers.save_terms(db, offer, ishaan, terms(compensation="₹15,000 per month",
                                               terms="3-month remote internship."))
    offers.approve(db, offer, ishaan)
    offers.send(db, offer, ishaan)
    offers.respond(db, offer, ishaan, accepted=True)

    # Kabir: rejected, the email is waiting in Approvals
    outcomes.change_outcome(db, apps["reject"], ApplicationOutcome.REJECTED, ishaan, reason_id=a_reason(db).id)
    decision_emails.queue_decision(db, apps["reject"], ApplicationOutcome.REJECTED, ishaan)

    # Ananya: submitted her task -> "To review"
    assignment = tasks.send_task(db, apps["pool"], editor_brief, ishaan, base_url=base)
    task_portal.submit_work(db, assignment, uploads=[], links_text=WORK, note=None)

    # Arjun: never submitted -> "Missed deadline"
    tasks.send_task(db, apps["missed"], designer_brief, ishaan, base_url=base)
    task_board.mark_missed(db, now=now_utc() + timedelta(hours=49))

    # Meera: asked for 48 more hours -> waiting in Approvals
    assignment = tasks.send_task(db, apps["extension"], editor_brief, ishaan, base_url=base)
    task_portal.request_extension(db, assignment, extra_hours=48, reason="University exams this week")

    # Vikram: interviewed, offer waiting for Ishaan's approval
    tasks.skip_task(db, apps["reschedule"], ishaan, "Strong portfolio, straight to interview")
    interview = interview_service.schedule(db, apps["reschedule"], ishaan,
                                           form(ishaan, mode="fixed", start=in_ist(30)), base_url=base)
    as_if_it_happened(db, interview)
    interview_service.mark_outcome(db, interview, ishaan, "completed")
    interview_service.save_feedback(db, interview, ishaan, "hire", "Sharp, and knows our clients' industries.")
    offer = offers.select_candidate(db, apps["reschedule"], ishaan)
    offers.save_terms(db, offer, ishaan, terms(compensation="₹35,000 per month", terms="Full-time, hybrid."))
    offers.submit(db, offer, ishaan)

    # Dev: invited to an interview, hasn't picked a slot yet
    tasks.skip_task(db, apps["slots"], ishaan, "Referred by a client")
    interview_service.schedule(db, apps["slots"], ishaan, form(ishaan, slot=[at(2, 11), at(3, 16)]), base_url=base)

    # Neha: interview tomorrow at 4 PM
    tasks.skip_task(db, apps["upcoming"], ishaan, "Strong portfolio")
    interview_service.schedule(db, apps["upcoming"], ishaan,
                               form(ishaan, mode="fixed", start=at(1, 16),
                                    meeting_link="https://meet.google.com/abc-defg-hij"), base_url=base)

    # Rohan: booked a slot, then asked to move it
    tasks.skip_task(db, apps["moved"], ishaan, "Strong portfolio")
    interview = interview_service.schedule(db, apps["moved"], ishaan,
                                           form(ishaan, slot=[at(2, 12), at(3, 15)]), base_url=base)
    interview_portal.book_slot(db, interview, interview.offered_slots[0], base_url=base)
    interview_portal.request_reschedule(db, interview, "I have a college exam that morning. Any time after 3 PM works.")

    # Sana: just applied (sits in Review)


def load() -> None:
    from database.connection import SessionLocal

    print("Building the demo database…")
    make_database()
    db = SessionLocal()
    try:
        fill(db)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    print("\n✅ Demo ready: 3 roles, 9 applications.\n"
          "   Riya → Hired (contract to prepare)      Kabir → Rejected (email in Approvals)\n"
          "   Ananya → task to review                  Arjun → missed his task deadline\n"
          "   Meera → extension request in Approvals   Vikram → offer waiting for approval\n"
          "   Dev → hasn't picked an interview slot    Sana → new applicant\n"
          "\nNow run:  python scripts/demo.py run")


def run() -> None:
    import uvicorn

    print("\n" + "=" * 60 + "\n  DEMO COPY of the RMS: made-up data, no emails go out.\n"
          "  Open http://127.0.0.1:8000  ·  stop with Ctrl+C\n" + "=" * 60 + "\n")
    uvicorn.run("main:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "load":
        load()
    elif command == "run":
        run()
    else:
        print(__doc__)