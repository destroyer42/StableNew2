"""Which picture sizes a profile version admits beyond its listed ones (LIMITS-IMAGE: I1, Q1, F1).

A profile lists the sizes it was written for (``geometries``; the first is the default). From the version that carries
a ``SizeRange``, any size the model itself can take is admitted, and one larger than every listed size runs with a
Preview warning (house rule N1: warn, don't block). Z-Image has its own area-based rule (``ZImageSizeRange``).

Pure data and arithmetic: no file, endpoint or GUI import.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

Geometries = Sequence[tuple[int, int]]


@dataclass(frozen=True, slots=True)
class SizeRange:
    """Both sides a multiple of ``stride`` and between the bounds; ``max_aspect`` limits long side over short side."""

    stride: int
    min_side: int
    max_side: int
    max_aspect: float | None = None

    def allows(self, width: object, height: object) -> bool:
        if type(width) is not int or type(height) is not int:
            return False
        if not all(
            self.min_side <= side <= self.max_side and not side % self.stride
            for side in (width, height)
        ):
            return False
        return self.max_aspect is None or max(width, height) <= self.max_aspect * min(width, height)

    def describe(self) -> str:
        text = (
            f"sides in multiples of {self.stride}, from {self.min_side} to {self.max_side} pixels"
        )
        if self.max_aspect is not None:
            text += f", at most {self.max_aspect:g}:1"
        return text


def size_allowed(listed: Geometries, rule: SizeRange | None, width: object, height: object) -> bool:
    """A listed size, or (from a version with a rule) any size the rule allows."""

    return (width, height) in tuple(listed) or (rule is not None and rule.allows(width, height))


def size_refusal(listed: Geometries, rule: SizeRange | None, width: object, height: object) -> str:
    supported = rule.describe() if rule is not None else ", ".join(f"{w}x{h}" for w, h in listed)
    return f"size {width}x{height} is not supported (supported: {supported})"


def beyond_listed(listed: Geometries, width: int, height: int) -> bool:
    """An unlisted size with a longer side, or more pixels, than every listed size."""

    if not listed or (width, height) in tuple(listed):
        return False
    return max(width, height) > max(max(pair) for pair in listed) or width * height > max(
        w * h for w, h in listed
    )


__all__ = ["SizeRange", "beyond_listed", "size_allowed", "size_refusal"]
