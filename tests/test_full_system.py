"""The whole RMS end to end: 3 roles, 6 candidates, every main path, with a scorecard.

Run:  pytest tests/test_full_system.py -s      (-s shows the scorecard)
"""
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select

from models.communication import EmailMessage
from models.enums import (ApplicationOutcome, ContractStatus, EmailStatus, ExtensionStatus, InterviewStatus,
                          RecordStatus, TaskStatus)
from models.enums import SystemField as S
from models.system import ScheduledJob
from services import (approvals, briefs, candidate_delete, contracts, decision_emails, forms, google_calendar,
                      interview_board, interview_portal, jobs, lookups, mailer, offers, outcomes, task_board,
                      task_portal, tasks)
from services import interviews as interview_service
from services import roles as role_service
from services import rounds as round_service
from services.clock import now_utc
from services.roles import RoleInput
from services.rounds import RoundInput
from tests.test_applications import submit
from tests.test_contracts import pdf as signed_pdf
from tests.test_interview_feedback import as_if_it_happened
from tests.test_interviews import form, in_ist
from tests.test_offer_contract import pdf as contract_pdf
from tests.test_offers import other_founder, terms
from tests.test_outcomes import a_reason
from tests.test_tasks import jobs_for, make_brief

BASE = "https://rms.test"
WORK = "https://drive.google.com/test-work"


# ---------- the cast ----------
@dataclass
class Person:
    name: str
    email: str
    phone: str


PEOPLE = {
    "hire": Person("Riya Sharma", "riya.test@example.com", "+91 98765 43211"),
    "reject": Person("Kabir Mehta", "kabir.test@example.com", "+91 98765 43212"),
    "pool": Person("Ananya Iyer", "ananya.test@example.com", "+91 98765 43213"),
    "missed": Person("Arjun Nair", "arjun.test@example.com", "+91 98765 43214"),
    "extension": Person("Meera Das", "meera.test@example.com", "+91 98765 43215"),
    "reschedule": Person("Vikram Rao", "vikram.test@example.com", "+91 98765 43216"),
}


# ---------- stand-in for Google (Calendar + Gmail) ----------
class FakeGoogle:
    """Remembers calendar events and emails instead of really creating or sending them."""

    def __init__(self):
        self.events, self.sent = {}, []

    def create_event(self, *, summary, description, start, end, attendee, meet, location=None):
        event_id = f"test-event-{len(self.events) + 1}"
        self.events[event_id] = {"start": start, "attendee": attendee}
        return event_id, "https://meet.google.com/test-meet" if meet else None

    def update_time(self, event_id, start, end):
        self.events.setdefault(event_id, {})["start"] = start

    def update_details(self, event_id, *, description, location):
        pass

    def delete_event(self, event_id):
        self.events.pop(event_id, None)

    def send_raw(self, raw):
        self.sent.append(raw)
        return f"test-message-{len(self.sent)}"


# ---------- the scorecard ----------
@dataclass
class Scorecard:
    passed: int = 0
    failures: list[str] = field(default_factory=list)
    page_times: dict[str, float] = field(default_factory=dict)

    def check(self, who: str, what: str, ok, got=None) -> bool:
        if ok:
            self.passed += 1
        else:
            self.failures.append(f"{who} · {what}" + (f"  (got: {got})" if got is not None else ""))
        return bool(ok)

    @contextmanager
    def journey(self, db, who: str):
        """Run one candidate's path. If it crashes, note it and carry on with the others."""
        nested = db.begin_nested()
        try:
            yield
            nested.commit()
        except Exception as exc:
            if nested.is_active:
                nested.rollback()
            self.failures.append(f"{who} · CRASHED: {type(exc).__name__}: {exc}")


def blocked(db, action) -> bool:
    """True if the action is refused. Either way, nothing it did is kept."""
    nested = db.begin_nested()
    try:
        action()
    except Exception:
        return True
    finally:
        if nested.is_active:
            nested.rollback()
    return False


# ---------- small helpers ----------
def open_round(db, founder, title, employment_type):
    role = role_service.create_role(db, RoleInput.from_form({
        "title": title, "employment_type": employment_type, "default_task_policy": "required",
        "owner_id": str(founder.id), "portfolio_required": True}), actor=founder)
    role_service.change_status(db, role, RecordStatus.OPEN, actor=founder)
    hiring_round = round_service.create_round(
        db, role, RoundInput.from_form({"name": f"{title} · Test round", "closes_on": "2030-12-31"}), actor=founder)
    version = forms.publish(db, forms.draft_version(forms.create_form(db, hiring_round, actor=founder)), actor=founder)
    round_service.change_status(db, hiring_round, RecordStatus.OPEN, actor=founder)
    return hiring_round, version, make_brief(db, founder, role)


def apply(db, hiring_round, version, person):
    return submit(db, hiring_round, version,
                  overrides={S.FULL_NAME: person.name, S.EMAIL: person.email, S.PHONE: person.phone})


def email(db, application, key):
    return db.scalar(select(EmailMessage).where(EmailMessage.application_id == application.id,
                                                EmailMessage.template_key == key).order_by(EmailMessage.id.desc()))


def interview_jobs(db, interview):
    return list(db.scalars(select(ScheduledJob).where(ScheduledJob.target_type == "interview",
                                                      ScheduledJob.target_id == interview.id)))


def stage_type(application):
    return application.current_stage.stage_type.value if application.current_stage else None


def book(db, interview):
    """Pick the first offered slot, the way the candidate's page does."""
    choices = [s for s in (interview.offered_slots or []) if isinstance(s, str)]
    choices += [moment.isoformat() for moment in interview_portal.open_slots(interview, now_utc())]
    for value in choices:
        try:
            interview_portal.book_slot(db, interview, value, base_url=BASE)
            return
        except interview_portal.BookingError:
            continue
    raise AssertionError(f"Couldn't book any of these slot values: {choices}")


# ---------- the test ----------
def test_full_system(signed_in_client, db_session):
    db = db_session
    client, founder = signed_in_client
    card = Scorecard()
    started = time.perf_counter()
    fake = FakeGoogle()
    google_calendar.set_override(fake)
    other = other_founder(db)  # a founder who is NOT the Hiring Director
    apps, assignments, interviews = {}, {}, {}

    # 1. Three open roles, each with a round, a published form and an approved task brief
    lookups.ensure_defaults(db)
    designer, designer_form, designer_brief = open_round(db, founder, "Graphic Designer", "intern")
    editor, editor_form, editor_brief = open_round(db, founder, "Video Editor", "freelancer")
    strategist, strategist_form, strategist_brief = open_round(db, founder, "Content Strategist", "full_time")
    card.check("Setup", "3 roles and rounds are open",
               all(r.status == RecordStatus.OPEN for r in (designer, editor, strategist)))
    card.check("Setup", "a non-Hiring-Director can't approve a task brief",
               blocked(db, lambda: briefs.approve(db, make_brief(db, founder, designer.job_role, approve=False), other)))

    # 2. Everyone applies
    with card.journey(db, "Applying"):
        where = {"hire": (designer, designer_form), "reject": (designer, designer_form),
                 "missed": (designer, designer_form), "pool": (editor, editor_form),
                 "extension": (editor, editor_form), "reschedule": (strategist, strategist_form)}
        for key, (hiring_round, version) in where.items():
            apps[key] = apply(db, hiring_round, version, PEOPLE[key]).application
            card.check(PEOPLE[key].name, "application saved and 'received' email queued",
                       email(db, apps[key], "application_received") is not None)
        card.check("Riya Sharma", "can't apply twice to the same round",
                   blocked(db, lambda: apply(db, designer, designer_form, PEOPLE["hire"])))
        repeat = apply(db, editor, editor_form, PEOPLE["hire"])
        apps["repeat"] = repeat.application
        card.check("Riya Sharma", "applying to a second role is marked as a repeat", repeat.is_repeat)

    # 3. Riya: task → interview → offer with contract → hired → signed contract
    with card.journey(db, "Riya (hired)"):
        who, app = "Riya (hired)", apps["hire"]
        assignment = assignments["hire"] = tasks.send_task(db, app, designer_brief, founder, base_url=BASE)
        card.check(who, "task sent, invitation email queued", email(db, app, "task_invitation") is not None)
        card.check(who, "moved to the Trial task stage", stage_type(app) == "task", got=stage_type(app))
        card.check(who, "deadline reminders scheduled", len(jobs_for(db, assignment)) > 0)
        task_portal.submit_work(db, assignment, uploads=[], links_text=WORK, note="Test: here is my work")
        card.check(who, "task submitted", assignment.status == TaskStatus.SUBMITTED, got=assignment.status)
        card.check(who, "'task received' email queued", email(db, app, "task_received") is not None)
        interview = interviews["hire"] = interview_service.schedule(
            db, app, founder, form(founder, mode="fixed", start=in_ist(48)), base_url=BASE)
        card.check(who, "interview set, calendar invite created", interview.calendar_event_id in fake.events)
        card.check(who, "Meet link added", bool(interview.meeting_link), got=interview.meeting_link)
        card.check(who, "info@ told the interview is set", email(db, app, "alert_interview") is not None)
        card.check(who, "interview reminders scheduled", len(interview_jobs(db, interview)) > 0)
        as_if_it_happened(db, interview)
        interview_service.mark_outcome(db, interview, founder, "completed")
        interview_service.save_feedback(db, interview, founder, "hire", "Test: strong portfolio and clear thinking")
        card.check(who, "a founder who isn't HD or role owner can't select",
                   blocked(db, lambda: offers.select_candidate(db, app, other)))
        offer = offers.select_candidate(db, app, founder)
        card.check(who, "moved to the Decision stage", stage_type(app) == "decision", got=stage_type(app))
        offers.save_terms(db, offer, founder, terms(), contract_pdf=contract_pdf())
        card.check(who, "a non-HD can't approve the offer", blocked(db, lambda: offers.approve(db, offer, other)))
        offers.approve(db, offer, founder)
        offers.send(db, offer, founder)
        letter = email(db, app, "offer_letter")
        card.check(who, "offer email queued with the contract attached",
                   letter is not None and bool(letter.attachment_file_ids))
        offers.respond(db, offer, founder, accepted=True)
        card.check(who, "accepting the offer makes them Hired", app.outcome == ApplicationOutcome.HIRED,
                   got=app.outcome)
        card.check(who, "info@ told about the hire", email(db, app, "alert_hired") is not None)
        contract = contracts.contract_for(db, app)
        card.check(who, "contract is waiting for signature",
                   contract is not None and contract.status == ContractStatus.PENDING_SIGNATURE,
                   got=contract and contract.status)
        contracts.mark_signed(db, contract, founder, signed_pdf())
        card.check(who, "signed contract saved", contract.status == ContractStatus.SIGNED, got=contract.status)

    # 4. Kabir: rejected, email waits for approval
    with card.journey(db, "Kabir (rejected)"):
        who, app = "Kabir (rejected)", apps["reject"]
        outcomes.change_outcome(db, app, ApplicationOutcome.REJECTED, founder, reason_id=a_reason(db).id)
        rejection = decision_emails.queue_decision(db, app, ApplicationOutcome.REJECTED, founder)
        card.check(who, "rejected with a reason",
                   app.outcome == ApplicationOutcome.REJECTED and app.rejection_reason_id is not None)
        card.check(who, "rejection email waits for approval", rejection.status == EmailStatus.AWAITING_APPROVAL,
                   got=rejection.status)

    # 5. Ananya: task → submitted → talent pool
    with card.journey(db, "Ananya (talent pool)"):
        who, app = "Ananya (talent pool)", apps["pool"]
        assignment = assignments["pool"] = tasks.send_task(db, app, editor_brief, founder, base_url=BASE)
        task_portal.submit_work(db, assignment, uploads=[], links_text=WORK, note=None)
        outcomes.change_outcome(db, app, ApplicationOutcome.TALENT_POOL, founder)
        pool_email = decision_emails.queue_decision(db, app, ApplicationOutcome.TALENT_POOL, founder)
        card.check(who, "moved to the talent pool", app.outcome == ApplicationOutcome.TALENT_POOL)
        card.check(who, "talent pool email waits for approval", pool_email.status == EmailStatus.AWAITING_APPROVAL)

    # 6. Arjun: gets a task and never submits (the job runner catches it later)
    with card.journey(db, "Arjun (missed task)"):
        who, app = "Arjun (missed task)", apps["missed"]
        assignment = assignments["missed"] = tasks.send_task(db, app, designer_brief, founder, base_url=BASE)
        card.check(who, "deadline reminder and 'missed' check scheduled", len(jobs_for(db, assignment)) >= 2,
                   got=len(jobs_for(db, assignment)))

    # 7. Meera: asks for more time → approved → submits
    with card.journey(db, "Meera (extension)"):
        who, app = "Meera (extension)", apps["extension"]
        assignment = assignments["extension"] = tasks.send_task(db, app, editor_brief, founder, base_url=BASE)
        extension = task_portal.request_extension(db, assignment, extra_hours=24,
                                                  reason="Test: university exams this week")
        card.check(who, "extension request shows on the Tasks page",
                   any(row.assignment.id == assignment.id for row in task_board.extension_requests(db)))
        card.check(who, "a non-HD can't approve the extension",
                   blocked(db, lambda: tasks.approve_extension(db, assignment, other, base_url=BASE)))
        tasks.approve_extension(db, assignment, founder, base_url=BASE)
        card.check(who, "extension approved", extension.status == ExtensionStatus.APPROVED, got=extension.status)
        card.check(who, "'extension approved' email queued", email(db, app, "task_extension_approved") is not None)
        task_portal.submit_work(db, assignment, uploads=[], links_text=WORK, note=None)
        card.check(who, "task submitted after the extension", assignment.status == TaskStatus.SUBMITTED)

    # 8. Vikram: task skipped → books a slot → asks to reschedule → new time → declines the offer
    with card.journey(db, "Vikram (reschedule, declines)"):
        who, app = "Vikram (reschedule, declines)", apps["reschedule"]
        card.check(who, "a non-HD can't skip a required task",
                   blocked(db, lambda: tasks.skip_task(db, app, other, "Test: skip")))
        tasks.skip_task(db, app, founder, "Test: strong portfolio, straight to interview")
        interview = interviews["reschedule"] = interview_service.schedule(db, app, founder, form(founder), base_url=BASE)
        card.check(who, "invitation to pick a slot queued",
                   interview.status == InterviewStatus.AWAITING_BOOKING
                   and email(db, app, "interview_invitation") is not None)
        book(db, interview)
        card.check(who, "candidate booked a slot, calendar invite created",
                   interview.status == InterviewStatus.SCHEDULED and interview.calendar_event_id in fake.events,
                   got=interview.status)
        first_time = interview.scheduled_start
        interview_portal.request_reschedule(db, interview, "Test: I have an exam at that time")
        card.check(who, "reschedule request shows on the Interviews page",
                   any(row.application.id == app.id for row in interview_board.reschedule_requests(db)))
        interview_service.change_time(db, interview, founder, form(founder, mode="fixed", start=in_ist(74)),
                                      base_url=BASE)
        card.check(who, "new time set", interview.scheduled_start != first_time)
        card.check(who, "calendar invite kept (moved, not lost)", interview.calendar_event_id in fake.events)
        as_if_it_happened(db, interview)
        interview_service.mark_outcome(db, interview, founder, "completed")
        interview_service.save_feedback(db, interview, founder, "maybe", "Test: good, but wants a higher salary")
        offer = offers.select_candidate(db, app, founder)
        offers.save_terms(db, offer, founder, terms())
        offers.approve(db, offer, founder)
        offers.send(db, offer, founder)
        offers.respond(db, offer, founder, accepted=False, note="Test: took another offer")
        card.check(who, "offer marked declined", offer.status.value == "declined", got=offer.status)
        card.check(who, "not hired", app.outcome != ApplicationOutcome.HIRED, got=app.outcome)
        card.check(who, "a non-HD can't delete a candidate",
                   blocked(db, lambda: candidate_delete.delete_candidate(db, app.candidate, other, "DELETE")))

    our_ids = {a.id for a in apps.values()}

    # 9. Approvals: the decision emails wait, then get approved in one go
    with card.journey(db, "Approvals"):
        waiting = [e for e in approvals.emails(db) if e.application_id in our_ids]
        card.check("Approvals", "rejection and talent pool emails are waiting",
                   {"rejection", "talent_pool"} <= {e.template_key for e in waiting},
                   got=sorted(e.template_key for e in waiting))
        page = client.get("/approvals?tab=emails").text
        card.check("Approvals", "the Approvals page lists Kabir's email",
                   PEOPLE["reject"].name in page or PEOPLE["reject"].email in page)
        mailer.approve(db, waiting, founder)
        card.check("Approvals", "all approved", all(e.status == EmailStatus.APPROVED for e in waiting),
                   got=[e.status.value for e in waiting])

    # 10. The job runner, 49 hours later: reminders, missed deadlines, sending
    later = now_utc() + timedelta(hours=49)
    try:
        mailer.turn_on(db, founder, skip_old=False)
        result = jobs.run_once(db, now=later)
        card.check("Job runner", "all due jobs ran without errors", result.jobs_failed == 0, got=result)
        missed = assignments.get("missed")
        card.check("Job runner", "Arjun's missed deadline was caught",
                   missed is not None and missed.status == TaskStatus.NOT_SUBMITTED, got=missed and missed.status)
        card.check("Job runner", "Arjun shows under 'Missed deadline'",
                   missed is not None and any(r.assignment.id == missed.id for r in task_board.missed(db, now=later)))
        card.check("Job runner", "Meera (with extension) was NOT marked missed",
                   assignments["extension"].status == TaskStatus.SUBMITTED)
        leftover = mailer.send_due(db, limit=200, now=later)
        card.check("Emails", "sending wasn't stopped", leftover.stopped is None, got=leftover.stopped)
        ours = list(db.scalars(select(EmailMessage).where(EmailMessage.application_id.in_(our_ids))))
        failed = [e.template_key for e in ours if e.status == EmailStatus.FAILED]
        card.check("Emails", "no email failed", not failed, got=failed)
        unsent = [e.template_key for e in ours if e.status == EmailStatus.APPROVED]
        card.check("Emails", "every approved email went out", not unsent, got=unsent)
    except Exception as exc:
        card.failures.append(f"Job runner · CRASHED: {type(exc).__name__}: {exc}")

    # 11. Every page opens
    pages = ["/", "/candidates", "/roles", "/briefs", "/settings", "/settings/emails", "/settings/calendar",
             "/notifications", "/tasks?tab=review", "/tasks?tab=waiting", "/tasks?tab=extensions",
             "/tasks?tab=missed", "/interviews?tab=upcoming", "/interviews?tab=waiting",
             "/interviews?tab=reschedule", "/interviews?tab=wrapup", "/interviews?tab=offers",
             "/interviews?tab=contracts", "/approvals?tab=emails", "/approvals?tab=offers",
             "/approvals?tab=briefs", "/approvals?tab=extensions", "/emails?tab=queued", "/emails?tab=sent",
             f"/apply/{designer.public_token}"]
    for hiring_round in (designer, editor, strategist):
        pages += [f"/roles/{hiring_round.job_role_id}", f"/rounds/{hiring_round.id}",
                  f"/rounds/{hiring_round.id}/pipeline"]
    for application in apps.values():
        pages += [f"/applications/{application.id}", f"/candidates/{application.candidate_id}"]
    pages += [tasks.task_link("", a) for a in assignments.values()]
    pages += [interview_service.booking_link("", i) for i in interviews.values()]
    for path in pages:
        start = time.perf_counter()
        try:
            status = client.get(path).status_code
        except Exception as exc:
            status = f"{type(exc).__name__}: {exc}"
        card.page_times[path] = time.perf_counter() - start
        card.check("Pages", f"{path} opens", status == 200, got=status)

    # 12. The scorecard
    ours = list(db.scalars(select(EmailMessage).where(EmailMessage.application_id.in_(our_ids))))
    statuses = Counter(e.status.value for e in ours)
    alerts = Counter(e.template_key for e in ours if (e.template_key or "").startswith("alert_"))
    people = Counter(a.outcome.value.replace("_", " ").title() for a in apps.values())
    slowest = max(card.page_times.items(), key=lambda item: item[1])
    average = sum(card.page_times.values()) / len(card.page_times)
    total = card.passed + len(card.failures)
    print("\n" + "\n".join([
        "═" * 62,
        "  BEING. RMS — full system check",
        "═" * 62,
        f"  Checks passed ...... {card.passed} / {total}  {'✅' if not card.failures else '❌'}",
        f"  Applications ....... {len(apps)} ({' · '.join(f'{k} {v}' for k, v in people.items())})",
        f"  Emails ............. {len(ours)} total · {statuses.get('sent', 0)} sent · "
        f"{statuses.get('failed', 0)} failed · {sum(e.requires_approval for e in ours)} needed approval",
        f"  Alerts to info@ .... {alerts.get('alert_interview', 0)} interview set · {alerts.get('alert_hired', 0)} hired",
        f"  Calendar invites ... {len(fake.events)} · Gmail sends: {len(fake.sent)}",
        f"  Pages checked ...... {len(card.page_times)} · average {average:.2f}s · "
        f"slowest {slowest[0]} ({slowest[1]:.2f}s)",
        f"  Total time ......... {time.perf_counter() - started:.1f}s",
        "═" * 62,
        *(["  WHAT WENT WRONG:"] + [f"   ✗ {f}" for f in card.failures] if card.failures else []),
    ]))
    assert not card.failures, f"{len(card.failures)} check(s) failed — see the list above"