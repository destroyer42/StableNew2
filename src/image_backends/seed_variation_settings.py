"""The variation-seed settings of a job (subseed, its strength, seed resize): what "off" is, and what a value may be.

One rule for every picture model: a second seed's noise is mixed into the first's by ``subseed_strength`` (0 is the
picture without it, 1 the second seed's own). Seed resize pastes the noise of another size; only some engines draw it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: Each setting's "off" value, and what already counts as off.
_SEED_VARIATION_OFF: tuple[tuple[str, float, tuple[Any, ...]], ...] = (
    ("subseed", -1, (None, -1)),
    ("subseed_strength", 0.0, (None, 0)),
    ("seed_resize_from_h", -1, (None, -1, 0)),
    ("seed_resize_from_w", -1, (None, -1, 0)),
)
#: The two settings a model that mixes a second seed but takes no seed resize keeps.
SUBSEED_KEYS = frozenset({"subseed", "subseed_strength"})
MAX_SUBSEED = 2**64 - 1


def _sections(config: Mapping[str, Any]) -> tuple[Any, ...]:
    return (config, config.get("txt2img"), config.get("pipeline"))


def has_seed_variation(config: Mapping[str, Any]) -> bool:
    """Whether a configuration carries any seed-variation setting that is not "off" (read-only)."""

    return any(
        isinstance(section, Mapping)
        and any(section.get(key) not in accepted for key, _off, accepted in _SEED_VARIATION_OFF)
        for section in _sections(config)
    )


def reset_seed_variation(
    config: dict[str, Any],
    changes: list[dict[str, Any]] | None = None,
    *,
    keep_subseed: bool = False,
) -> dict[str, Any]:
    """Switch off every seed-variation setting a configuration carries (in place), whatever model it selects.

    ``keep_subseed`` leaves the subseed and its strength, for a model that mixes a second seed but takes no seed
    resize. ``changes`` receives one ``{"setting", "from", "to"}`` record per distinct change.
    """

    for section in _sections(config):
        if not isinstance(section, dict):
            continue
        for key, off, accepted in _SEED_VARIATION_OFF:
            value = section.get(key)
            if value in accepted or (keep_subseed and key in SUBSEED_KEYS):
                continue
            record = {"setting": key, "from": value, "to": off}
            if changes is not None and record not in changes:
                changes.append(record)
            section[key] = off
    return config


def variation_problems(section: Mapping[str, Any]) -> list[str]:
    """What a model that takes a variation seed, but no seed resize, refuses in one section of a frozen job."""

    problems = []
    strength = section.get("subseed_strength")
    if strength is not None and (
        isinstance(strength, bool)
        or not isinstance(strength, int | float)
        or not 0 <= strength <= 1
    ):
        problems.append(f"subseed_strength {strength!r} is outside 0 to 1")
    subseed = section.get("subseed")
    if subseed is not None and (type(subseed) is not int or not -1 <= subseed <= MAX_SUBSEED):
        problems.append(f"subseed {subseed!r} is outside -1 to {MAX_SUBSEED}")
    for key in ("seed_resize_from_h", "seed_resize_from_w"):
        if section.get(key) not in (None, -1, 0):
            problems.append(f"{key} is unsupported")
    return problems


__all__ = [
    "MAX_SUBSEED",
    "SUBSEED_KEYS",
    "has_seed_variation",
    "reset_seed_variation",
    "variation_problems",
]
