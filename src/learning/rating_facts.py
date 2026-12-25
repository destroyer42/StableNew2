"""PHONE-LEARNED-SLOW: what a saved rating says about itself, worked out once for each read of the rating log.

The planner and the publication rule look at every rating for every model. Most of a look is the same for all of them:
hashing the frozen experiment, reading its model identity, the prompt's context. ``RatingFacts`` keeps those answers for
the rows of one ``RatingLog``. It lives and dies with that log, so a new or changed rating is always looked at afresh.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, TypeVar, cast

T = TypeVar("T")


class RatingFacts:
    """The rows must not change while this is in use. A look that raises is not kept: it raises again each time."""

    def __init__(self) -> None:
        #: By the row's ``id``; the row is held too, so no other row can get its id.
        self._held: dict[int, tuple[Mapping[str, Any], dict[str, Any]]] = {}

    def once(self, row: Mapping[str, Any], name: str, make: Callable[[], T]) -> T:
        found = self._held.setdefault(id(row), (row, {}))[1]
        if name not in found:
            found[name] = make()
        return cast(T, found[name])


__all__ = ["RatingFacts"]
