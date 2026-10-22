import pytest

from models.enums import LookupCategory
from services import lookups
from services.lookups import OptionError
from tests.factories import make_user

CHANNEL = LookupCategory.SOURCE_CHANNEL


def labels(db, category=CHANNEL, active_only=False):
    return [o.label for o in lookups.list_options(db, category, active_only=active_only)]


def test_defaults_are_added_once(db_session):
    lookups.ensure_defaults(db_session)
    assert "Instagram" in labels(db_session)
    assert "No-show" in labels(db_session, LookupCategory.REJECTION_REASON)
    assert lookups.ensure_defaults(db_session) == 0  # second run adds nothing


def test_new_option_goes_to_the_end(db_session):
    founder = make_user(db_session)
    lookups.add_option(db_session, CHANNEL, "Test Option End", actor=founder)
    assert labels(db_session)[-1] == "Test Option End"


def test_duplicate_options_are_refused_regardless_of_capitals(db_session):
    founder = make_user(db_session)
    lookups.add_option(db_session, CHANNEL, "Test Option Dup", actor=founder)
    with pytest.raises(OptionError):
        lookups.add_option(db_session, CHANNEL, "test option dup", actor=founder)


def test_option_can_be_renamed(db_session):
    founder = make_user(db_session)
    option = lookups.add_option(db_session, CHANNEL, "Test Option Old", actor=founder)
    lookups.rename_option(db_session, option, "Test Option New", actor=founder)
    assert "Test Option New" in labels(db_session)
    assert "Test Option Old" not in labels(db_session)


def test_option_can_move_up(db_session):
    founder = make_user(db_session)
    lookups.add_option(db_session, CHANNEL, "Test Option A", actor=founder)
    b = lookups.add_option(db_session, CHANNEL, "Test Option B", actor=founder)
    lookups.move_option(db_session, b, "up", actor=founder)
    order = labels(db_session)
    assert order.index("Test Option B") < order.index("Test Option A")


def test_hidden_options_stay_but_leave_the_active_list(db_session):
    founder = make_user(db_session)
    option = lookups.add_option(db_session, CHANNEL, "Test Option Hide", actor=founder)
    lookups.toggle_option(db_session, option, actor=founder)
    assert "Test Option Hide" in labels(db_session)
    assert "Test Option Hide" not in labels(db_session, active_only=True)