"""RECIPES-2: the form of each clip recipe: what ``recipe_save`` checks against and what the phone's editor draws.

Wider than the sets a sheet offers while the PC is away: every engine (a recipe may name one that needs a tick, which
is still given for each ask), the negative prompt, the helper LoRA slots and, for Continue clip, the hand-off pick.
The image forms are the settings sets of their own packages. Nothing here queues.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from src.app.phone_control import clip_helpers
from src.app.phone_control.clip_sets import (
    LABELS,
    RECIPE_FORM_VERSION,
    SETTINGS_VERSION,
    length_entry,
    make_video_set,
    rerun_set,
)
from src.app.phone_control.continue_sets import ACTION as CONTINUE
from src.app.phone_control.continue_sets import PICK_LABELS, continue_set
from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.sections_engines import engine_catalog
from src.video.finishing_controls import NUMBER_KNOBS
from src.video.handoff_frame import DEFAULT_PICK, PICK_AT
from src.video.motion_rerun import DURATION_MAX_SECONDS
from src.video.wan_helper_loras import HALVES, accepts_helper_loras

#: What a clip recipe never holds: a moment belongs to one clip, and upscale and deflicker (VIDEO-13-CONTROLS) are
#: the take's post-process; only the smoothing method and factor are saved (VIDEO-13-RECIPE-METHOD).
_NOT_SAVED: Final = frozenset(
    {"frame_s", "upscale", "deflicker", "deflicker_direction", *(k for k, *_r in NUMBER_KNOBS)}
)


def helper_spec() -> Any:
    """A workflow that takes helper LoRAs, to check a recipe's choice with; ``None`` when none is installed."""

    return next(
        (item.spec for item in engine_catalog().engines if accepts_helper_loras(item.spec)), None
    )


def helper_entries() -> list[dict[str, Any]]:
    """The helper slots as ordinary settings (the keys the clip sheets send)."""

    found = clip_helpers.catalog([item.spec for item in engine_catalog().engines])
    if found is None:
        return []
    choices = [choice_entry(clip_helpers.NO_HELPER, "None")]
    choices += [choice_entry(item["id"], item["label"]) for item in found["helpers"]]
    entries: list[dict[str, Any]] = []
    for number in range(1, found["slots"] + 1):
        key, label = f"helper_{number}", f"Helper {number}"
        entries.append(entry(key, label, "choice", choices=choices, group="advanced"))
        entries.extend(
            entry(
                f"{key}_{half}",
                f"{label} {half}",
                "number",
                minimum=0,
                maximum=found["maximum"],
                step=found["step"],
                group="advanced",
            )
            for half in HALVES
        )
    return entries


def _continue_settings() -> list[dict[str, Any]]:
    found = continue_set(length_entry(0.5, DURATION_MAX_SECONDS), version=SETTINGS_VERSION)
    kept = [item for item in found["settings"] if item["key"] not in _NOT_SAVED]
    picks = [choice_entry(name, label) for name, label in PICK_LABELS.items() if name != PICK_AT]
    shaped = [
        {**item, "choices": picks, "default": DEFAULT_PICK} if item["key"] == "frame" else item
        for item in kept
    ]
    # RC-4: the desktop's Continue form has a Smooth playback box (PR #661), so a Continue recipe may hold it. The
    # phone's Continue sheet draws none, and says so when a recipe names one.
    return [*shaped, entry("smooth", LABELS["smooth"], "toggle", default=True, group="advanced")]


def _settings(target: str) -> list[dict[str, Any]] | None:
    if target == CONTINUE:
        return _continue_settings()
    if target == "rerun_clip":
        return rerun_set()
    if target != "make_video":
        return None
    catalog = engine_catalog()
    if catalog.default is None:
        return None
    found = make_video_set(
        catalog.engines,
        catalog.default.workflow_id,
        min(item.entry["length"]["min_s"] for item in catalog.engines),
        max(item.entry["length"]["max_s"] for item in catalog.engines),
    )
    return [item for item in found if item["key"] not in _NOT_SAVED]


def form_version(target: str) -> int:
    """The version of one recipe form: only ``continue_clip`` (which gained ``smooth``) is past the action sets'."""

    return RECIPE_FORM_VERSION if target == CONTINUE else SETTINGS_VERSION


def clip_form(target: str) -> dict[str, Any] | None:
    """The set of one clip recipe, without the ticks; ``None`` for a form this PC cannot check."""

    settings = _settings(target)
    if settings is None:
        return None
    return setting_set(
        target, [*settings, *helper_entries()], version=form_version(target), action=target
    )


def check_helpers(target: str, values: Mapping[str, Any]) -> None:
    """Refuses (``ActionRefused``, in the desktop validator's words) a helper choice that could never run."""

    _rest, slots = clip_helpers.split(values)
    if not slots:
        return
    named = engine_catalog().get(str(values.get("workflow_id") or ""))
    spec = named.spec if named is not None else helper_spec()
    clip_helpers.checked(target, spec, slots, form_version(target))


__all__: Sequence[str] = (
    "check_helpers",
    "clip_form",
    "form_version",
    "helper_entries",
    "helper_spec",
)
