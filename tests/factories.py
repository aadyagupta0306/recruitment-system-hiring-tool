from models import Application, Candidate, Form, FormVersion, HiringRound, JobRole, Question, User
from models.enums import EmploymentType, FormVersionStatus, QuestionType, SystemField


def make_user(db, email="director@test.being"):
    user = User(full_name="Test Director", email=email, is_hiring_director=True)
    db.add(user)
    db.flush()
    return user


def make_round(db, title="Graphic Designer", name="Round 1"):
    role = JobRole(title=title, employment_type=EmploymentType.INTERN)
    hiring_round = HiringRound(name=name, job_role=role)
    db.add(role)
    db.flush()
    return hiring_round


def make_published_form(db, hiring_round):
    form = Form(hiring_round=hiring_round, title="Apply to BEING.")
    version = FormVersion(form=form, version_number=1, status=FormVersionStatus.PUBLISHED)
    version.questions = [
        Question(position=1, question_type=QuestionType.SHORT_TEXT, label="Full name",
                 is_required=True, system_key=SystemField.FULL_NAME),
        Question(position=2, question_type=QuestionType.EMAIL, label="Email",
                 is_required=True, system_key=SystemField.EMAIL),
    ]
    db.add(form)
    db.flush()
    return form, version



def make_application(db, email="cand@test.being"):
    hiring_round = make_round(db)
    _, version = make_published_form(db, hiring_round)
    candidate = Candidate(full_name="Test Candidate", email=email, phone="9000000001")
    application = Application(candidate=candidate, hiring_round=hiring_round, form_version=version)
    db.add(application)
    db.flush()
    return application