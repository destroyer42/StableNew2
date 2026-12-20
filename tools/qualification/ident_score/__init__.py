"""LORA-ID-01A: is a generated face the same person as the reference? A flag and a pre-sort, never the verdict.

Not imported by the app. The model libraries are imported only when the real detector is loaded.
"""

from tools.qualification.ident_score.models import ModelRefused, load_detector
from tools.qualification.ident_score.score import (
    BUCKETS,
    Face,
    ReferenceRefused,
    ReferenceSet,
    bucket_of,
    build_reference_set,
    score_clip,
    score_images,
)

__all__ = [
    "BUCKETS",
    "Face",
    "ModelRefused",
    "ReferenceRefused",
    "ReferenceSet",
    "bucket_of",
    "build_reference_set",
    "load_detector",
    "score_clip",
    "score_images",
]
