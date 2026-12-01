"""Takes every screenshot for the in-app guide, from the DEMO copy (made-up data only).

  python scripts/screenshots.py                  -> reload the demo, then take all screenshots
  python scripts/screenshots.py --skip-load      -> use the demo as it is
  python scripts/screenshots.py dashboard tasks-review   -> only these screenshots
Saved to static/guide/<name>.png
"""
import os
import re
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

os.environ["RMS_DEMO"] = "1"
os.environ["STORAGE_BACKEND"] = "memory"
os.environ["RUN_JOBS"] = "false"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
OUT = ROOT / "static" / "guide"
HD, FOUNDER = "Ishaan", "Aadya"  # Hiring Director, and a founder who isn't


@dataclass
class Shot:
    name: str
    url: str
    person: str = HD          # who's signed in
    phone: bool = False       # candidate pages: phone-sized
    part: str | None = None   # close-up of the card with this heading (else the whole screen)
    click: str | None = None  # click this text first (e.g. to open a box)
    full: bool = False        # the whole page, top to bottom


def lookups() -> dict:
    """Find the demo's ids (people, rounds, links) so the screenshots point at the right pages."""
    from sqlalchemy import select

    from database.connection import SessionLocal
    from models import Application, Candidate, HiringRound, JobRole
    from models.communication import EmailMessage
    from models.interview import Interview
    from models.task import TaskAssignment, TaskBrief
    from services import forms, offers, tasks
    from services import interviews as interview_service

    db = SessionLocal()
    try:
        def app(name, role="%"):
            return db.scalar(select(Application).join(Candidate).join(Application.hiring_round).join(JobRole)
                             .where(Candidate.full_name == name, JobRole.title.like(role))
                             .order_by(Application.id))

        def round_of(title):
            return db.scalar(select(HiringRound).join(JobRole).where(JobRole.title == title))

        def task_of(application):
            return db.scalar(select(TaskAssignment).where(TaskAssignment.application_id == application.id))

        def interview_of(application):
            return db.scalar(select(Interview).where(Interview.application_id == application.id))

        def email_of(application, key):
            return db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                        EmailMessage.template_key == key))

        designer = round_of("Graphic Designer")
        people = {k: app(n) for k, n in {"riya": "Riya Sharma", "kabir": "Kabir Mehta", "ananya": "Ananya Iyer",
                                         "arjun": "Arjun Nair", "meera": "Meera Das", "vikram": "Vikram Rao",
                                         "dev": "Dev Patel", "sana": "Sana Khan",
                                         "neha": "Neha Joshi", "rohan": "Rohan Gupta"}.items()}
        return {
            **{k: a.id for k, a in people.items()},
            "riya_repeat": app("Riya Sharma", "Video Editor").id,
            "sana_person": people["sana"].candidate_id,
            "riya_person": people["riya"].candidate_id,
            "role": designer.job_role_id, "round": designer.id,
            "form": forms.get_form(db, designer).id, "apply": designer.public_token,
            "brief": db.scalar(select(TaskBrief.id).order_by(TaskBrief.id)),
            "meera_task": tasks.task_link("", task_of(people["meera"])),
            "ananya_task": tasks.task_link("", task_of(people["ananya"])),
            "dev_booking": interview_service.booking_link("", interview_of(people["dev"])),
            "dev_interview": interview_of(people["dev"]).id,
            "rohan_interview": interview_of(people["rohan"]).id,
            "neha_booking": interview_service.booking_link("", interview_of(people["neha"])),
            "vikram_offer": offers.current_offer(db, people["vikram"]).id,
            "kabir_email": email_of(people["kabir"], "rejection").id,
            "riya_email": email_of(people["riya"], "offer_letter").id,
        }
    finally:
        db.close()


def shots(i: dict) -> list[Shot]:
    return [
        # Getting started
        Shot("who", "/who", part="Who's working"),
        Shot("dashboard", "/"),
        Shot("dashboard-full", "/", full=True),
        Shot("notifications", "/notifications"),
        Shot("help-home", "/help"),
        # Roles, rounds & the apply form
        Shot("roles", "/roles"),
        Shot("role-new", "/roles/new", full=True),
        Shot("role-page", f"/roles/{i['role']}"),
        Shot("round-new", f"/roles/{i['role']}/rounds/new", full=True),
        Shot("round-page", f"/rounds/{i['round']}", full=True),
        Shot("form-builder", f"/forms/{i['form']}", full=True),
        Shot("apply-form", f"/apply/{i['apply']}", phone=True),
        Shot("apply-form-full", f"/apply/{i['apply']}", phone=True, full=True),
        # Reviewing
        Shot("pipeline", f"/rounds/{i['round']}/pipeline"),
        Shot("candidates", "/candidates"),
        Shot("application", f"/applications/{i['sana']}", full=True),
        Shot("application-top", f"/applications/{i['sana']}"),
        Shot("application-repeat", f"/applications/{i['riya_repeat']}"),
        Shot("candidate-profile", f"/candidates/{i['riya_person']}"),
        Shot("application-note", f"/applications/{i['sana']}", part="Note"),
        Shot("application-decision", f"/applications/{i['sana']}", part="Decision"),
        Shot("application-stage", f"/applications/{i['sana']}", part="Stage"),
        Shot("application-contact", f"/applications/{i['sana']}", part="Contact"),
        # Trial tasks
        Shot("briefs", "/briefs"),
        Shot("brief-new", "/briefs/new", full=True),
        Shot("brief-page", f"/briefs/{i['brief']}", full=True),
        Shot("task-send", f"/applications/{i['sana']}", part="Trial task"),
        Shot("task-sent", f"/applications/{i['meera']}", part="Trial task"),
        Shot("task-submitted", f"/applications/{i['ananya']}", part="Trial task"),
        Shot("tasks-review", "/tasks?tab=review"),
        Shot("tasks-waiting", "/tasks?tab=waiting"),
        Shot("tasks-extensions", "/tasks?tab=extensions"),
        Shot("tasks-missed", "/tasks?tab=missed"),
        Shot("task-portal", i["meera_task"], phone=True, full=True),
        Shot("task-portal-submitted", i["ananya_task"], phone=True),
        # Interviews
        Shot("interview-new", f"/applications/{i['sana']}/interviews/new", full=True),
        Shot("interview-card", f"/applications/{i['dev']}", part="Interview"),
        Shot("interview-done", f"/applications/{i['riya']}", part="Interview"),
        Shot("interviews-waiting", "/interviews?tab=waiting"),
        Shot("interviews-upcoming", "/interviews?tab=upcoming"),
        Shot("interview-change", f"/interviews/{i['rohan_interview']}/change", full=True),
        Shot("interviews-reschedule", "/interviews?tab=reschedule"),
        Shot("interview-reschedule-card", f"/applications/{i['rohan']}", part="Interview"),
        Shot("interview-portal-booked", i["neha_booking"], phone=True, full=True),
        Shot("interview-portal", i["dev_booking"], phone=True, full=True),
        # Decisions
        Shot("decision-reject", f"/applications/{i['sana']}", part="Decision", click="Reject"),
        Shot("rejected", f"/applications/{i['kabir']}"),
        # Offers & contracts
        Shot("offer-card", f"/applications/{i['vikram']}", part="Offer"),
        Shot("offer-edit", f"/offers/{i['vikram_offer']}/edit", full=True),
        Shot("hired", f"/applications/{i['riya']}"),
        Shot("contract-card", f"/applications/{i['riya']}", part="Contract"),
        Shot("interviews-offers", "/interviews?tab=offers"),
        Shot("interviews-contracts", "/interviews?tab=contracts"),
        # Approvals
        Shot("approvals-emails", "/approvals?tab=emails"),
        Shot("approvals-offers", "/approvals?tab=offers"),
        Shot("approvals-extensions", "/approvals?tab=extensions"),
        Shot("approvals-email-edit", f"/approvals/emails/{i['kabir_email']}", full=True),
        Shot("approvals-founder", "/approvals?tab=offers", person=FOUNDER),
        # Emails
        Shot("emails-queued", "/emails?tab=queued"),
        Shot("emails-sent", "/emails?tab=sent"),
        Shot("email-detail", f"/emails/{i['riya_email']}", full=True),
        Shot("email-templates", "/settings/emails"),
        Shot("email-template-edit", "/settings/emails/rejection", full=True),
        # Settings
        Shot("settings", "/settings", full=True),
        Shot("settings-calendar", "/settings/calendar"),
        # Privacy
        Shot("delete-candidate", f"/applications/{i['sana']}", part="Delete this candidate",
             click="Delete this candidate"),
        # Taken last: these change the demo or sign out
        Shot("share-link", f"/forms/{i['form']}", part="Share"),
        Shot("form-draft", f"/forms/{i['form']}", click="Edit form (new draft)", full=True),
        Shot("login", "/logout", part="Sign in"),
    ]


def wait_for_server() -> bool:
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"{BASE}/health", timeout=2) as response:
                if response.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def close_up(page, heading: str):
    """The card (box) whose heading or summary matches `heading`, or None if not found."""
    text = re.compile(re.escape(heading), re.I)
    for container in (".card", "details"):
        target = page.locator(container).filter(
            has=page.locator("h1, h2, h3, h4, summary").filter(has_text=text)).last
        if target.count():
            return target
    return None


def take(only: list[str]) -> None:
    from playwright.sync_api import sync_playwright

    ids = lookups()
    wanted = [s for s in shots(ids) if not only or s.name in only]
    OUT.mkdir(parents=True, exist_ok=True)
    report = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        desk = browser.new_context(viewport={"width": 1366, "height": 860}, device_scale_factor=1.5)
        phone = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                    is_mobile=True, has_touch=True)
        signed_in_as = None
        for shot in wanted:
            context = phone if shot.phone else desk
            page = context.new_page()
            try:
                if not shot.phone and signed_in_as != shot.person:
                    page.goto(f"{BASE}/demo-login?as={shot.person}")
                    signed_in_as = shot.person
                page.goto(BASE + shot.url, wait_until="networkidle")
                if shot.click:
                    page.get_by_text(shot.click, exact=False).first.click()
                    page.wait_for_load_state("networkidle")
                    page.wait_for_timeout(300)
                if shot.url == "/logout":
                    signed_in_as = None
                path = str(OUT / f"{shot.name}.png")
                if shot.part:
                    target = close_up(page, shot.part)
                    if target is not None:
                        target.scroll_into_view_if_needed()
                        target.screenshot(path=path)
                        report.append(f"  ✅ {shot.name}")
                    else:
                        page.screenshot(path=path, full_page=True)
                        report.append(f"  ⚠️  {shot.name}: no '{shot.part}' box found, took the whole page")
                else:
                    page.screenshot(path=path, full_page=shot.full)
                    report.append(f"  ✅ {shot.name}")
            except Exception as exc:
                report.append(f"  ❌ {shot.name}: {type(exc).__name__}: {str(exc).splitlines()[0]}")
            finally:
                page.close()
        browser.close()

    print("\n".join(["", "Screenshots → static/guide/", *report,
                     f"\n{sum('✅' in r for r in report)} of {len(report)} done."]))


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--skip-load" not in sys.argv:
        print("Reloading the demo with fresh data…")
        subprocess.run([sys.executable, "scripts/demo.py", "load"], check=True)

    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        env={**os.environ}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_for_server():
            print("❌ The demo didn't start. Run  python scripts/demo.py run  to see the error.")
            return
        take(args)
    finally:
        server.terminate()


if __name__ == "__main__":
    main()