"""The product's rating code that the matrix uses: the task format, its registration, its answers.  Nothing here queues.

The verdict words and the text cleaning are the ones a finished batch's own sitting uses, so both read the same.
"""

from __future__ import annotations

from src.app.batch_inbox.rating_sitting import MAX_ITEMS, VERDICTS, one_line
from src.app.review_gateway_ratings import default_rating_folder
from src.video.rating_set_rules import register_checked
from src.video.video_eval_rating_task import (
    SCHEMA,
    OutcomeRefused,
    RatingSpecError,
    sitting_outcome,
    validate_spec,
)

__all__ = [
    "MAX_ITEMS",
    "SCHEMA",
    "VERDICTS",
    "OutcomeRefused",
    "RatingSpecError",
    "default_rating_folder",
    "one_line",
    "register_checked",
    "sitting_outcome",
    "validate_spec",
]
