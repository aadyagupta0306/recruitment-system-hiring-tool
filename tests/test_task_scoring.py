from decimal import Decimal

import pytest

from models.enums import TaskRecommendation
from services.task_scoring import average_score, recommendation_for


@pytest.mark.parametrize(
    "average, expected",
    [
        ("4.00", TaskRecommendation.PROGRESS),
        ("3.50", TaskRecommendation.PROGRESS),    # exactly on the line -> progress
        ("3.49", TaskRecommendation.BORDERLINE),
        ("3.00", TaskRecommendation.BORDERLINE),  # exactly 3.0 is borderline, not reject
        ("2.99", TaskRecommendation.REJECT),
        ("1.00", TaskRecommendation.REJECT),
    ],
)
def test_score_bands_match_the_sop(average, expected):
    assert recommendation_for(Decimal(average)) == expected


def test_average_score_rounds_to_two_decimals():
    assert average_score([5, 4, 3, 3, 2]) == Decimal("3.40")


def test_scores_outside_1_to_5_are_rejected():
    with pytest.raises(ValueError):
        average_score([5, 4, 6, 3, 2])