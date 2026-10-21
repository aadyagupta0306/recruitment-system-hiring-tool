"""Trial-task scoring rules from the SOP (section 6.5).

Scores produce a RECOMMENDATION only. Nothing here changes a candidate's
stage or outcome — founders make that decision.
"""
from decimal import ROUND_HALF_UP, Decimal

from models.enums import TaskRecommendation
from models.task import TaskScorecard

PROGRESS_THRESHOLD = Decimal("3.5")  # 3.5 and above -> recommend interview
REJECT_THRESHOLD = Decimal("3.0")    # below 3.0 -> recommend rejection


def average_score(scores: list[int]) -> Decimal:
    if not scores:
        raise ValueError("At least one score is required.")
    if any(score < 1 or score > 5 for score in scores):
        raise ValueError("Scores must be between 1 and 5.")
    average = Decimal(sum(scores)) / Decimal(len(scores))
    return average.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def recommendation_for(average: Decimal) -> TaskRecommendation:
    if average >= PROGRESS_THRESHOLD:
        return TaskRecommendation.PROGRESS
    if average < REJECT_THRESHOLD:
        return TaskRecommendation.REJECT
    return TaskRecommendation.BORDERLINE  # 3.0 to below 3.5: needs a second founder's review


def build_scorecard(assignment, reviewer, *, understanding, creativity, execution,
                    detail, instructions, feedback=None) -> TaskScorecard:
    """Create a scorecard with its average and recommendation filled in."""
    average = average_score([understanding, creativity, execution, detail, instructions])
    return TaskScorecard(
        assignment=assignment,
        reviewer=reviewer,
        understanding_score=understanding,
        creativity_score=creativity,
        execution_score=execution,
        detail_score=detail,
        instructions_score=instructions,
        average_score=average,
        recommendation=recommendation_for(average),
        feedback=feedback,
    )