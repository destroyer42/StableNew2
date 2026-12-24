"""CLIP-LENGTH-COST: the engines section's lengths with about how long each takes on this PC.

The numbers come from the duration history the application already holds (``duration_stats_service``), across output
sizes: the phone's picture decides the size only when the clip is made. Sent only to a gateway that lists
``clip_times``; without it the section is what it was.
"""

from __future__ import annotations

from typing import Any

from src.app.phone_control.plan import ControlContext, Section
from src.app.phone_control.sections_engines import engine_catalog
from src.utils import review_gateway_flags as gateway_flags
from src.video.length_times import engine_times, time_words

TIMES_FEATURE = gateway_flags.CLIP_TIMES


def with_times(section: Section, context: ControlContext, registry: Any = None) -> Section:
    """``section`` with ``length.times`` (one for each of ``presets_frames``) and ``length.default_time``."""

    stats = getattr(context.app, "duration_stats_service", None)
    if stats is None:
        return section
    catalog = engine_catalog(registry)
    entries = []
    for entry in section.body["engines"]:
        engine = catalog.get(entry["id"])
        if engine is None:
            entries.append(entry)
            continue
        length = entry["length"]
        frames = [*length["presets_frames"], length["default_frames"]]
        found, _ = engine_times(
            stats, (engine.workflow_id, engine.spec.workflow_version), None, frames
        )
        words = [time_words(found[count]) for count in frames]
        entries.append(
            {**entry, "length": {**length, "times": words[:-1], "default_time": words[-1]}}
        )
    return Section(section.name, {**section.body, "engines": entries}, section.truncated)


__all__ = ["TIMES_FEATURE", "with_times"]
