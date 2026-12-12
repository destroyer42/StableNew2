"""The closed words a picture finding is made of: what is wrong and where (SMART-REVIEW-200).

A leaf module, so that both the answer contract (``image_review``) and the request contract (``contracts``) can use the
lists without importing each other. ``tests/ai_assist/test_image_review.py`` pins them to the qualification harness and
to Review's own finding categories.
"""

from __future__ import annotations

#: Review's finding categories a model can judge from pixels alone (``Prompt adherence`` needs a prompt, which never leaves).
CATEGORIES: tuple[str, ...] = (
    "Face",
    "Hands",
    "Anatomy",
    "Composition",
    "Rendering artifact",
    "General / local issue",
)
#: A 3 x 3 grid, row-major, plus the whole image.
ZONES: tuple[str, ...] = (
    "top_left", "top", "top_right", "left", "center", "right", "bottom_left", "bottom", "bottom_right",
)  # fmt: skip
WHOLE_IMAGE = "whole_image"
REGIONS: tuple[str, ...] = (*ZONES, WHOLE_IMAGE)
#: The most findings one answer about a picture may name.
MAX_ANSWER_FINDINGS = 6
