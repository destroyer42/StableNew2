"""CLIP-LENGTH-COST: about how long each clip length takes on this PC (pure; no Tk, no I/O).

The history is ``(frames, seconds)`` of finished clips of one engine. A length with enough runs of its own is their
median; otherwise the median time per frame of the engine's runs is scaled by the length. With too little history
there is no number.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from typing import Any

#: Fewer finished clips than this say nothing (the rule of the phone's batch estimate).
MIN_SAMPLES = 3
NO_DATA = "no data yet"


def expected_seconds(
    samples: Iterable[tuple[int, float]], lengths: Iterable[int]
) -> dict[int, float | None]:
    """The expected run time of each of ``lengths`` (frame counts) from ``samples`` of ``(frames, seconds)``."""

    usable = [(frames, seconds) for frames, seconds in samples if frames > 0 and seconds > 0]
    rate = (
        statistics.median(seconds / frames for frames, seconds in usable)
        if len(usable) >= MIN_SAMPLES
        else None
    )
    found: dict[int, float | None] = {}
    for length in lengths:
        own = [seconds for frames, seconds in usable if frames == length]
        if len(own) >= MIN_SAMPLES:
            found[length] = statistics.median(own)
        else:
            found[length] = None if rate is None else rate * length
    return found


def time_words(seconds: float | None) -> str:
    """ "about 4 min": coarse words, never a false precision."""

    if seconds is None:
        return NO_DATA
    if seconds < 45:
        return "under 1 min"
    minutes = max(1, int(seconds / 60 + 0.5))
    if minutes < 60:
        return f"about {minutes} min"
    hours, rest = divmod(5 * int(minutes / 5 + 0.5), 60)
    return f"about {hours} h {rest} min" if rest else f"about {hours} h"


def engine_times(
    stats: Any, identity: tuple[str, str], size: tuple[int, int] | None, lengths: Sequence[int]
) -> tuple[dict[int, float | None], bool]:
    """``expected_seconds`` from the duration history (``stats.clip_samples``), and whether other sizes were used."""

    samples, other_sizes = stats.clip_samples(*identity, size)
    return expected_seconds(samples, lengths), other_sizes


def length_times_line(
    stats: Any,
    identity: tuple[str, str],
    size: tuple[int, int] | None,
    options: Sequence[Any],
) -> str:
    """One line for a form: each of ``options`` (``label``, ``frames``) with its expected time."""

    found, other_sizes = engine_times(stats, identity, size, [item.frames for item in options])
    if all(seconds is None for seconds in found.values()):
        return f"Time on this PC: {NO_DATA}"
    shown = " · ".join(f"{item.label}: {time_words(found[item.frames])}" for item in options)
    return f"Time on this PC: {shown}" + (" (from other sizes)" if other_sizes else "")


__all__ = [
    "MIN_SAMPLES",
    "NO_DATA",
    "engine_times",
    "expected_seconds",
    "length_times_line",
    "time_words",
]
