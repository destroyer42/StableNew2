"""Name an upscaler Forge does not have before its job is queued (PRESET-UPSCALER-NAME).

Reads only the resource list the app already holds. A list that was never read, or that is only the model folder's file
names (it misses the built-in upscalers), is unknown and never blocks a job. Nothing is substituted.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Mapping
from typing import Any

from src.queue.backend_dependency import classify_record

#: Forge's latent hires modes and "no upscaler" are not in the upscaler list.
_NOT_LISTED = ("latent", "none")


def listed_upscaler_names(app_state: Any) -> tuple[str, ...]:
    """The upscaler names Forge itself reported; empty when unknown."""

    resources = getattr(app_state, "resources", None)
    if not isinstance(resources, Mapping):
        return ()
    names: list[str] = []
    for entry in resources.get("upscalers") or ():
        raw = getattr(entry, "raw", None)
        # The folder fallback or a saved copy is not Forge's current list, so it never refuses a job.
        if isinstance(raw, Mapping) and ("path" in raw or "saved_copy" in raw):
            return ()
        name = str(getattr(entry, "name", "") or "").strip()
        if name:
            names.append(name)
    return tuple(names)


def _wanted(record: Any) -> Iterable[str]:
    for stage in getattr(record, "stages", ()) or ():
        if not getattr(stage, "enabled", False):
            continue
        key = {"txt2img": "hr_upscaler", "upscale": "upscaler"}.get(stage.stage_type)
        if key == "hr_upscaler" and record.config.get("enable_hr") is False:
            continue
        name = str((stage.extra or {}).get(key) or "").strip() if key else ""
        if name and not name.lower().startswith(_NOT_LISTED):
            yield name


def missing_upscaler_message(records: Iterable[Any], app_state: Any) -> str | None:
    """Why these records cannot be queued, in plain words, or ``None``."""

    names = listed_upscaler_names(app_state)
    if not names:
        return None
    by_folded = {name.casefold(): name for name in names}
    missing: list[str] = []
    for record in records:
        for name in _wanted(record):
            if (
                name.casefold() not in by_folded
                and name not in missing
                and classify_record(record).held_by_webui_outage
            ):
                missing.append(name)
    if not missing:
        return None
    lines = []
    for name in missing:
        close = difflib.get_close_matches(name.casefold(), by_folded, n=3, cutoff=0.4)
        choices = [by_folded[key] for key in close] or list(names)
        label = "Closest installed" if close else "Installed"
        lines.append(f"The upscaler '{name}' is not installed. {label}: {', '.join(choices)}.")
    return " ".join(lines)
