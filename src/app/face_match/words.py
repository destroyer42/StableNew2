"""The words of a face match. The number is the cosine similarity of the two faces; the words are only a reading aid."""

from __future__ import annotations

from dataclasses import dataclass

#: Changes when the scorer, its model files or how a clip's number is made change: older cached scores are then not used.
SCORER_VERSION = "ident_score/1+buffalo_l+median8"

SCORED = "scored"
NO_FACE = "no_face"
#: The reference has no face, or more than one, so there is nothing to compare with.
NO_REFERENCE_FACE = "no_reference_face"

#: Reading aids, not limits: nothing is decided at them.
STRONG_FROM = 0.50
FAIR_FROM = 0.30


@dataclass(frozen=True, slots=True)
class FaceMatch:
    status: str
    score: float | None = None

    def __post_init__(self) -> None:
        if (self.status == SCORED) != (self.score is not None):
            raise ValueError("only a scored match has a number")
        if self.status not in {SCORED, NO_FACE, NO_REFERENCE_FACE}:
            raise ValueError("unknown face match status")
        if self.score is not None and not -1.0 <= self.score <= 1.0:
            raise ValueError("a similarity lies between -1 and 1")

    @property
    def word(self) -> str:
        if self.score is None:
            return ""
        shown = round(self.score, 2)  # the word agrees with the number shown beside it
        return "strong" if shown >= STRONG_FROM else "fair" if shown >= FAIR_FROM else "weak"

    @property
    def line(self) -> str:
        if self.score is not None:
            return f"Face match: {self.word} ({self.score:.2f})"
        if self.status == NO_FACE:
            return "Face match: no face found"
        return "Face match: the reference does not show exactly one face"
