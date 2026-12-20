"""Names the data set shares with the face score (``tools/qualification/ident_score``)."""

from __future__ import annotations

BUCKETS = ("front", "three_quarter", "side")
# The score has no usable cut for side views, so nothing is ranked or rejected on a side score.
NO_CUT_BUCKETS = ("side",)
MAX_REFERENCES = 8
FLAG_NO_FACE = "no_face"
FLAG_MULTIPLE = "multiple_faces"
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
