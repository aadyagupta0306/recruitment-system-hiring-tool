from enum import Enum


class AccessLevel(str, Enum):
    ADMIN = "admin"
    FOUNDER = "founder"
    HR_MEMBER = "hr_member"
    VIEWER = "viewer"


class EmploymentType(str, Enum):
    INTERN = "intern"
    FREELANCER = "freelancer"
    FULL_TIME = "full_time"
    PART_TIME = "part_time"


class RecordStatus(str, Enum):
    """Lifecycle of a job role or hiring round."""
    DRAFT = "draft"
    OPEN = "open"
    PAUSED = "paused"
    CLOSED = "closed"
    ARCHIVED = "archived"


class TaskPolicy(str, Enum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    NOT_APPLICABLE = "not_applicable"


class StageType(str, Enum):
    """What kind of step a workflow stage is. Automations hook onto these."""
    REVIEW = "review"
    SHORTLIST = "shortlist"
    TASK = "task"
    INTERVIEW = "interview"
    DECISION = "decision"
    CUSTOM = "custom"


class LookupCategory(str, Enum):
    """Configurable dropdown lists HR can edit."""
    REJECTION_REASON = "rejection_reason"
    SOURCE_CHANNEL = "source_channel"
    SOURCE_POST = "source_post"



class FormVersionStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CLOSED = "closed"
    SUPERSEDED = "superseded"  # replaced by a newer published version


class QuestionType(str, Enum):
    SHORT_TEXT = "short_text"
    LONG_TEXT = "long_text"
    MULTIPLE_CHOICE = "multiple_choice"
    CHECKBOXES = "checkboxes"
    DROPDOWN = "dropdown"
    LINK = "link"
    FILE_UPLOAD = "file_upload"
    DATE = "date"
    NUMBER = "number"
    EMAIL = "email"
    PHONE = "phone"


class SystemField(str, Enum):
    """Marks the mandatory questions the system relies on."""
    FULL_NAME = "full_name"
    EMAIL = "email"
    PHONE = "phone"
    RESUME = "resume"
    EXPECTED_PAY = "expected_pay"
    SOURCE_CHANNEL = "source_channel"
    SOURCE_POST = "source_post"
    PORTFOLIO = "portfolio"


class ApplicationOutcome(str, Enum):
    """Where the application stands overall — separate from its pipeline stage."""
    ACTIVE = "active"
    ON_HOLD = "on_hold"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    TALENT_POOL = "talent_pool"
    HIRED = "hired"


class DuplicateMatchReason(str, Enum):
    PHONE = "phone"
    OTHER = "other"


class DuplicateStatus(str, Enum):
    OPEN = "open"
    SAME_PERSON = "same_person"
    DIFFERENT_PERSON = "different_person"



class TaskBriefStatus(str, Enum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    ARCHIVED = "archived"


class TaskStatus(str, Enum):
    DRAFT = "draft"                  # prepared, invitation not yet approved/sent
    SENT = "sent"
    SUBMITTED = "submitted"
    NOT_SUBMITTED = "not_submitted"  # deadline passed with nothing received
    SKIPPED = "skipped"              # task deliberately not given (reason required)
    CANCELLED = "cancelled"


class ExtensionStatus(str, Enum):
    REQUESTED = "requested"
    APPROVED = "approved"
    DECLINED = "declined"


class TaskRecommendation(str, Enum):
    """Advisory only — never changes a candidate's status by itself."""
    PROGRESS = "progress"
    BORDERLINE = "borderline"
    REJECT = "reject"



class InterviewStatus(str, Enum):
    AWAITING_BOOKING = "awaiting_booking"
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    NO_SHOW = "no_show"
    CANCELLED = "cancelled"


class InterviewRecommendation(str, Enum):
    HIRE = "hire"
    MAYBE = "maybe"
    NO_HIRE = "no_hire"


class OfferStatus(str, Enum):
    PREPARING = "preparing"                  # candidate selected, offer being drafted
    AWAITING_APPROVAL = "awaiting_approval"  # waiting for Hiring Director
    APPROVED = "approved"
    SENT = "sent"
    ACCEPTED = "accepted"                    # this is when the candidate counts as Hired
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


class ContractStatus(str, Enum):
    NOT_PREPARED = "not_prepared"
    PENDING_SIGNATURE = "pending_signature"
    SIGNED = "signed"
    CANCELLED = "cancelled"
    NOT_APPLICABLE = "not_applicable"



class EmailStatus(str, Enum):
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobType(str, Enum):
    TASK_DEADLINE_REMINDER = "task_deadline_reminder"  # 6 hours before deadline
    TASK_DEADLINE_PASSED = "task_deadline_passed"
    TASK_REVIEW_OVERDUE = "task_review_overdue"        # submitted, unreviewed for 48h
    INTERVIEW_REMINDER_24H = "interview_reminder_24h"
    INTERVIEW_REMINDER_1H = "interview_reminder_1h"
    FORM_AUTO_CLOSE = "form_auto_close"
    HIRING_SUMMARY = "hiring_summary"                  # daily/weekly digest


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"