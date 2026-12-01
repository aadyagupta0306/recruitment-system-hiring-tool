"""The in-app guide: its sections, its 'How do I…?' topics, and which guide page helps with which RMS page."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Section:
    slug: str
    title: str
    group: str
    summary: str
    icon: str


@dataclass(frozen=True)
class Topic:
    section: str
    anchor: str
    question: str
    keywords: str = ""
    quick: bool = False  # shown as a "How do I…?" card on the Help home

    @property
    def url(self) -> str:
        return f"/help/{self.section}#{self.anchor}"


GROUPS = ["Basics", "Everyday work", "Hiring Director", "Reference"]

SECTIONS = [
    Section("getting-started", "Getting started", "Basics",
            "Signing in, picking who's working, and reading the dashboard.", "👋"),
    Section("journey", "A candidate's journey", "Basics",
            "The whole hiring flow on one page, from applying to being hired.", "🧭"),
    Section("roles-and-rounds", "Roles, rounds & the apply form", "Everyday work",
            "Create a job role, open a hiring round, publish the form and share the link.", "📋"),
    Section("reviewing", "Reviewing applicants", "Everyday work",
            "The pipeline board, reading an application, moving people along and keeping notes.", "🔎"),
    Section("tasks", "Trial tasks", "Everyday work",
            "Briefs, sending tasks, extensions, missed deadlines and reviewing work.", "📝"),
    Section("interviews", "Interviews", "Everyday work",
            "Time slots or a fixed time, bookings, rescheduling and feedback.", "🎙️"),
    Section("decisions", "Rejecting & the talent pool", "Everyday work",
            "Closing an application kindly, and the emails that go with it.", "✉️"),
    Section("offers", "Offers & contracts", "Everyday work",
            "Selecting someone, writing and sending the offer, and the contract.", "🤝"),
    Section("approvals", "Approvals", "Hiring Director",
            "Everything that waits for the Hiring Director, in one place.", "✅"),
    Section("emails", "Emails", "Hiring Director",
            "The on/off switch, what's been sent, failures, and changing the wording.", "📬"),
    Section("settings", "Settings", "Hiring Director",
            "Dropdown lists and the Google Calendar and Gmail connection.", "⚙️"),
    Section("automatic", "What happens automatically", "Reference",
            "Reminders, missed deadlines, the 9 AM summary and alerts to info@.", "⏱️"),
    Section("privacy", "Privacy & deleting data", "Reference",
            "Candidate consent, and removing someone completely when they ask.", "🛡️"),
    Section("faq", "FAQ & troubleshooting", "Reference",
            "Quick answers when something looks wrong.", "❓"),
]
SECTION_BY_SLUG = {s.slug: s for s in SECTIONS}

TOPICS = [
    # Getting started
    Topic("getting-started", "sign-in", "Sign in and pick who's working", "login google who person"),
    Topic("getting-started", "dashboard", "Read the dashboard", "home overview numbers waiting"),
    Topic("getting-started", "notifications", "Check notifications", "alerts bell unread"),
    Topic("getting-started", "switch", "Switch to another founder", "switch person sign out"),
    # Journey
    Topic("journey", "overview", "See the whole hiring flow", "process steps stages flow"),
    # Roles & rounds
    Topic("roles-and-rounds", "create-role", "Create a job role", "new role job position", quick=True),
    Topic("roles-and-rounds", "open-round", "Open a hiring round", "round batch dates open"),
    Topic("roles-and-rounds", "apply-form", "Build and publish the apply form", "form questions publish"),
    Topic("roles-and-rounds", "share-link", "Share the apply link", "link url post instagram linkedin", quick=True),
    Topic("roles-and-rounds", "close-round", "Pause or close a round", "pause close stop applications"),
    # Reviewing
    Topic("reviewing", "board", "Use the pipeline board", "pipeline board columns stages kanban"),
    Topic("reviewing", "candidate-page", "Read an application", "application answers cv resume portfolio"),
    Topic("reviewing", "move", "Move someone to the next stage", "move stage shortlist next"),
    Topic("reviewing", "notes", "Add a note about someone", "note comment remark"),
    Topic("reviewing", "duplicates", "Handle 'Applied before' and possible duplicates", "duplicate repeat same person"),
    Topic("reviewing", "whatsapp", "Message a candidate on WhatsApp", "whatsapp phone message"),
    # Tasks
    Topic("tasks", "briefs", "Write or upload a task brief", "brief pdf write task assignment"),
    Topic("tasks", "approve-brief", "Approve a task brief", "approve brief"),
    Topic("tasks", "send-task", "Send a trial task", "send task assignment deadline", quick=True),
    Topic("tasks", "skip-task", "Skip the task for someone", "skip no task"),
    Topic("tasks", "extensions", "Handle an extension request", "extension more time deadline extend", quick=True),
    Topic("tasks", "review-work", "Review submitted work", "submitted work review files links"),
    Topic("tasks", "missed", "When someone misses the deadline", "missed late deadline not submitted"),
    Topic("tasks", "cancel-task", "Cancel a task", "cancel task wrong"),
    # Interviews
    Topic("interviews", "schedule-slots", "Invite someone to pick an interview slot", "interview slots book invite", quick=True),
    Topic("interviews", "schedule-fixed", "Set an interview at a fixed time", "interview fixed time agreed"),
    Topic("interviews", "reschedule", "Handle a reschedule request or change the time", "reschedule change time move interview", quick=True),
    Topic("interviews", "meeting-link", "Add or change the meeting link", "meet zoom link google meet"),
    Topic("interviews", "after", "Mark how the interview went", "completed no show cancelled"),
    Topic("interviews", "feedback", "Give interview feedback", "feedback hire maybe recommendation"),
    Topic("interviews", "interviews-page", "See all interviews at once", "interviews list upcoming week calendar"),
    # Decisions
    Topic("decisions", "reject", "Reject someone", "reject no decline", quick=True),
    Topic("decisions", "talent-pool", "Move someone to the talent pool", "talent pool later keep"),
    Topic("decisions", "hold", "Put someone on hold or mark them withdrawn", "hold pause withdrawn"),
    Topic("decisions", "decision-emails", "Send (or skip) the decision email", "rejection email talent pool email"),
    # Offers
    Topic("offers", "select", "Select a candidate", "select choose final", quick=True),
    Topic("offers", "terms", "Write the offer", "offer pay salary start date terms"),
    Topic("offers", "contract", "Attach the contract to the offer", "contract pdf attach"),
    Topic("offers", "approve-offer", "Approve an offer", "approve offer", quick=True),
    Topic("offers", "send-offer", "Send the offer", "send offer email"),
    Topic("offers", "response", "Record accepted or declined", "accepted declined hired response"),
    Topic("offers", "signed", "Finish the contract", "signed contract upload"),
    # Approvals
    Topic("approvals", "what", "What waits in Approvals", "approvals badge waiting"),
    Topic("approvals", "emails", "Approve emails, one or all at once", "approve all emails bulk", quick=True),
    Topic("approvals", "edit-email", "Edit an email before approving it", "edit change wording email"),
    # Emails
    Topic("emails", "switch", "Turn email sending on or off", "sending on off switch pause", quick=True),
    Topic("emails", "tabs", "See what's queued, sent or failed", "queued sent failed outbox"),
    Topic("emails", "retry", "Retry or cancel a failed email", "failed retry cancel"),
    Topic("emails", "test", "Send a test email", "test email check"),
    Topic("emails", "templates", "Change an email's wording", "template wording words text"),
    # Settings
    Topic("settings", "lists", "Edit dropdown lists (rejection reasons, sources)", "lists reasons sources dropdown"),
    Topic("settings", "calendar", "Connect Google Calendar and Gmail", "google calendar gmail connect"),
    # Automatic
    Topic("automatic", "reminders", "Reminders candidates get", "reminder automatic"),
    Topic("automatic", "missed-auto", "How missed deadlines are caught", "missed automatic"),
    Topic("automatic", "summary", "The 9 AM daily summary", "summary morning daily 9am"),
    Topic("automatic", "alerts", "Alerts to info@", "info alert interview hired"),
    # Privacy
    Topic("privacy", "consent", "How candidates agree to their data being used", "consent privacy agree"),
    Topic("privacy", "delete", "Delete a candidate completely", "delete remove erase privacy data", quick=True),
    # FAQ
    Topic("faq", "faq", "Common questions and fixes", "help problem wrong error stuck"),
]


def topics_for(slug: str) -> list[Topic]:
    return [t for t in TOPICS if t.section == slug]


def grouped() -> list[tuple[str, list[Section]]]:
    return [(group, [s for s in SECTIONS if s.group == group]) for group in GROUPS]


def neighbours(slug: str) -> tuple[Section | None, Section | None]:
    index = [s.slug for s in SECTIONS].index(slug)
    before = SECTIONS[index - 1] if index > 0 else None
    after = SECTIONS[index + 1] if index + 1 < len(SECTIONS) else None
    return before, after


def search_index() -> list[dict]:
    """What the search box on the Help home looks through."""
    return [{"q": t.question, "url": t.url, "section": SECTION_BY_SLUG[t.section].title,
             "k": f"{t.question} {t.keywords} {SECTION_BY_SLUG[t.section].title}".lower()} for t in TOPICS]


# Which guide page explains which RMS page (first match wins, so specific ones come first)
PAGE_HELP = [
    (r"^/help", None),
    (r"^/$", "getting-started#dashboard"),
    (r"^/notifications", "getting-started#notifications"),
    (r"^/rounds/\d+/pipeline", "reviewing#board"),
    (r"^/applications/\d+/interviews", "interviews#schedule-slots"),
    (r"^/interviews/\d+/change", "interviews#reschedule"),
    (r"^/(forms|form-versions|questions)", "roles-and-rounds#apply-form"),
    (r"^/(roles|rounds|stages)", "roles-and-rounds"),
    (r"^/(candidates|applications)", "reviewing"),
    (r"^/briefs", "tasks#briefs"),
    (r"^/tasks", "tasks"),
    (r"^/interviews", "interviews"),
    (r"^/offers", "offers#terms"),
    (r"^/approvals", "approvals"),
    (r"^/emails", "emails"),
    (r"^/settings/emails", "emails#templates"),
    (r"^/settings/calendar", "settings#calendar"),
    (r"^/settings", "settings"),
]


def help_for(path: str) -> str | None:
    for pattern, target in PAGE_HELP:
        if re.match(pattern, path):
            return f"/help/{target}" if target else None
    return None