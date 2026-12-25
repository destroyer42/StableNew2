"""How long the named parts of one piece of work took, for its own log line.

Whoever logs the work opens ``collect``; the code it runs names its parts with ``part`` or ``add``. Without a collector
they do nothing. A part inside another counts in both. Parts run on the collector's own thread only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

_PARTS: ContextVar[dict[str, float] | None] = ContextVar("part_times", default=None)


@contextmanager
def collect() -> Iterator[dict[str, float]]:
    """Gives ``part name -> seconds``, filled while the block runs."""

    found: dict[str, float] = {}
    token = _PARTS.set(found)
    try:
        yield found
    finally:
        _PARTS.reset(token)


def add(name: str, seconds: float) -> None:
    found = _PARTS.get()
    if found is not None:
        found[name] = found.get(name, 0.0) + seconds


@contextmanager
def part(name: str) -> Iterator[None]:
    began = perf_counter()
    try:
        yield
    finally:
        add(name, perf_counter() - began)


__all__ = ["add", "collect", "part"]
