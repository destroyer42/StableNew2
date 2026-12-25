"""Which picture sizes a profile version admits beyond its listed ones (LIMITS-IMAGE: I1, Q1, F1).

A profile lists the sizes it was written for (``geometries``; the first is the default). From the version that carries
a ``SizeRange``, any size the model itself can take is admitted, and one larger than every listed size runs with a
Preview warning (house rule N1: warn, don't block). Z-Image has its own area-based rule (``ZImageSizeRange``).

A size that is still outside is refused with the nearest supported one (``nearest_size``). It is only ever offered: the
owner chooses it, nothing here or in a caller changes a size.

Pure data and arithmetic: no file, endpoint or GUI import.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

Geometries = Sequence[tuple[int, int]]


@dataclass(frozen=True, slots=True)
class SizeRange:
    """Both sides a multiple of ``stride`` and between the bounds; ``max_aspect`` limits long side over short side,
    ``max_pixels`` width times height."""

    stride: int
    min_side: int
    max_side: int
    max_aspect: float | None = None
    max_pixels: int | None = None

    def allows(self, width: object, height: object) -> bool:
        if type(width) is not int or type(height) is not int:
            return False
        if not all(
            self.min_side <= side <= self.max_side and not side % self.stride
            for side in (width, height)
        ):
            return False
        if self.max_pixels is not None and width * height > self.max_pixels:
            return False
        return self.max_aspect is None or max(width, height) <= self.max_aspect * min(width, height)

    def describe(self) -> str:
        text = (
            f"sides in multiples of {self.stride}, from {self.min_side} to {self.max_side} pixels"
        )
        if self.max_aspect is not None:
            text += f", at most {self.max_aspect:g}:1"
        if self.max_pixels is not None:
            side = math.isqrt(self.max_pixels)
            text += f", in all at most {side}x{side}"
        return text


def other_sizes_text(rule: SizeRange | None) -> str:
    """What a model's note adds after its tested sizes; nothing for a version without a rule."""

    if rule is None:
        return ""
    return f" (other sizes run too: {rule.describe()}, with a warning above the tested ones)"


def size_allowed(listed: Geometries, rule: SizeRange | None, width: object, height: object) -> bool:
    """A listed size, or (from a version with a rule) any size the rule allows."""

    return (width, height) in tuple(listed) or (rule is not None and rule.allows(width, height))


def size_refusal(listed: Geometries, rule: SizeRange | None, width: object, height: object) -> str:
    """Why this size is refused, with the nearest supported one first: some places cut a long reason short."""

    supported = rule.describe() if rule is not None else ", ".join(f"{w}x{h}" for w, h in listed)
    nearest = nearest_size(listed, rule, width, height)
    offer = f"; the nearest is {nearest[0]}x{nearest[1]}" if nearest is not None else ""
    return f"size {width}x{height} is not supported{offer} (supported: {supported})"


def _in_bounds(rule: SizeRange, width: float, height: float) -> tuple[float, float]:
    """``width`` x ``height`` brought inside the rule's bounds, its shape kept as far as they let it."""

    if rule.max_aspect is not None:
        width = min(width, height * rule.max_aspect)
        height = min(height, width * rule.max_aspect)
    grow = max(1.0, rule.min_side / min(width, height))
    shrink = min(1.0, rule.max_side / (max(width, height) * grow))
    if rule.max_pixels is not None:
        shrink = min(shrink, math.sqrt(rule.max_pixels / (width * height)) / grow)
    width, height = (max(side * grow * shrink, rule.min_side) for side in (width, height))
    return width, height


def nearest_size(
    listed: Geometries, rule: SizeRange | None, width: object, height: object
) -> tuple[int, int] | None:
    """The supported size closest in shape to this one, then in pixel count.

    ``None`` when there is nothing to offer: the size is supported, a side is not a positive whole number, or no
    supported size was found.
    """

    if type(width) is not int or type(height) is not int or width < 1 or height < 1:
        return None
    if size_allowed(listed, rule, width, height):
        return None
    if rule is None:
        options = [(w, h) for w, h in listed]
        wide, high = float(width), float(height)
    else:
        wide, high = _in_bounds(rule, width, height)
        sides = [
            {
                math.floor(side / rule.stride) * rule.stride,
                math.ceil(side / rule.stride) * rule.stride,
            }
            for side in (wide, high)
        ]
        options = [(w, h) for w in sorted(sides[0]) for h in sorted(sides[1]) if rule.allows(w, h)]
    shape = math.log(wide / high)
    return min(
        options,
        key=lambda size: (
            round(abs(math.log(size[0] / size[1]) - shape), 9),
            abs(size[0] * size[1] - wide * high),
        ),
        default=None,
    )


def beyond_listed(listed: Geometries, width: int, height: int) -> bool:
    """An unlisted size with a longer side, or more pixels, than every listed size."""

    if not listed or (width, height) in tuple(listed):
        return False
    return max(width, height) > max(max(pair) for pair in listed) or width * height > max(
        w * h for w, h in listed
    )


__all__ = [
    "SizeRange",
    "beyond_listed",
    "nearest_size",
    "other_sizes_text",
    "size_allowed",
    "size_refusal",
]
