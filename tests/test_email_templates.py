import pytest

from services.email_templates import TemplateError, render, validate_template


def test_render_fills_placeholders():
    text = "Hi {{candidate_name}}, thanks for applying to {{ role_title }}."
    result = render(text, {"candidate_name": "Riya", "role_title": "Graphic Designer"})
    assert result == "Hi Riya, thanks for applying to Graphic Designer."


def test_render_refuses_when_a_value_is_missing():
    with pytest.raises(TemplateError):
        render("Hi {{candidate_name}}, your deadline is {{task_deadline}}.", {"candidate_name": "Riya"})


def test_validate_catches_typos_in_placeholders():
    with pytest.raises(TemplateError):
        validate_template("Your application", "Hi {{candiate_name}}")  # typo