"""PHONE-CONTROL P4: the clip settings, their descriptor sets and the one check of what a phone asked.

Keys are the shared ones of ``src/video/make_modes.py`` (and V1's tweak names); the PC checks every value with
``validate_settings`` and, for an engine that needs it, the owner's tick against the current sentence. Pure.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from src.app.phone_control.clip_helpers import VARIED_LABELS
from src.app.phone_control.clip_helpers import arms as helper_arms
from src.app.phone_control.continue_sets import continue_set
from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_engines import Engine, engine_catalog
from src.app.phone_control.validate import SettingError, validate_settings
from src.app.review_gateway_protocol import ActionInput
from src.video.finishing_controls import (
    DEFAULT_DEFLICKER,
    DEFAULT_SMOOTH_FACTOR,
    DEFAULT_SMOOTH_METHOD,
    DEFAULT_UPSCALE,
    DIRECTION_AUTO,
    DIRECTION_CHOICES,
    NUMBER_KNOBS,
    SMOOTH_FACTOR_CHOICES,
    SMOOTH_METHOD_CHOICES,
    UPSCALE_CHOICES,
)
from src.video.licence_attestation import declared_attestation
from src.video.motion_intent import MOTION_PHRASE_MAX
from src.video.motion_presets import NO_PRESET_ID, NO_PRESET_LABEL, PRESETS, preset_by_id
from src.video.motion_rerun import DURATION_MAX_SECONDS, PROMPT_MAX, SEED_RANDOM

#: Raise when a key below is removed or changes meaning. It is the version of every clip *action* set (make, again,
#: continue, the batch); a phone that renders a lower one is told the PC's keys it does not know are tolerated, so a
#: raise also loosens ``setting_unknown`` for those actions. RC-4 therefore leaves it alone (see RECIPE_FORM_VERSION).
SETTINGS_VERSION: Final = 1
#: The version of the ``continue_clip`` *recipe* form only. History: 2 (RECIPES-3 RC-4) added ``smooth`` (the Continue
#: sheet itself has none: a joined clip is always smoothed). A phone that sends 1 is still answered: every key of the
#: older form is kept.
RECIPE_FORM_VERSION: Final = 2
#: The tick and the version of the sentence it was given for.
TICK: Final = "licence_attestation"
TICK_VERSION: Final = "attestation_version"
#: Every setting a clip takes, in the order changes are listed.
LABELS: Final[Mapping[str, str]] = {
    "motion_asset": "Movement",  # PM-3: Follow a movement
    "align": "Line up",
    "frame": "Start picture",
    "workflow_id": "Engine",
    "duration_seconds": "Length",
    "preset": "Motion preset",
    "motion": "Motion words",
    "prompt": "Prompt",
    "negative": "Negative prompt",
    "seed": "Seed",
    "smooth": "Smooth playback",
    "smooth_method": "Smoothing method",  # VIDEO-13-CONTROLS: the PC's Finish fold names the same four
    "smooth_factor": "Smoothing factor",
    "upscale": "Upscale",
    "deflicker": "Deflicker",
    "deflicker_direction": "Deflicker direction",  # VIDEO-13-JOB-INPUTS: same names as the PC's Finish fold
    **{key: label for key, label, *_rest in NUMBER_KNOBS},
    "helpers": "Helpers",
    "ltx_lora": "LTX LoRA",
    "more_motion": "More motion",
    "less_motion": "Less motion",
    "whole_driver": "Whole movement",  # ANIM-LONG: Follow a movement
    "join_blend": "Join blend",
    "pose_cache": "Pose cache",
    **VARIED_LABELS,
}
#: What variants may differ in.
VARY: Final[Mapping[str, tuple[str, ...]]] = {
    "make_video": (
        "workflow_id",
        "duration_seconds",
        "preset",
        "motion",
        "prompt",
        "seed",
        "smooth",
        *VARIED_LABELS,
    ),
    "rerun_clip": ("duration_seconds", "preset", "motion", "prompt", "seed", *VARIED_LABELS),
}


# -- the settings sets -------------------------------------------------------------------------------------------------


def _preset_choices() -> list[dict[str, Any]]:
    named = [choice_entry(preset.preset_id, preset.label) for preset in PRESETS]
    return [choice_entry(NO_PRESET_ID, NO_PRESET_LABEL), *named]


def preset_label(preset_id: Any) -> str:
    found = preset_by_id(preset_id)
    return NO_PRESET_LABEL if found is None else found.label


def length_entry(minimum: float, maximum: float) -> dict[str, Any]:
    return entry(
        "duration_seconds",
        LABELS["duration_seconds"],
        "number",
        minimum=minimum,
        maximum=maximum,
        step=0.1,
        unit="s",
        help="The PC uses the engine's nearest length.",
    )


def _words_entry(key: str, limit: int, *, group: str = "") -> dict[str, Any]:
    return entry(key, LABELS[key], "text", max_length=limit, group=group)


def _seed_entry() -> dict[str, Any]:
    return {**entry("seed", LABELS["seed"], "seed", default=SEED_RANDOM), "default_label": "New"}


def _tick_entry(version: str, text: str) -> dict[str, Any]:
    tick = entry(TICK, "Confirm: not sexually explicit", "attest", help=text)
    return {**tick, "version": version}


def make_video_set(
    engines: Sequence[Engine], default: str, minimum: float, maximum: float
) -> list[dict[str, Any]]:
    return [
        entry(
            "workflow_id",
            LABELS["workflow_id"],
            "choice",
            choices=[choice_entry(item.key, item.label) for item in engines],
            default=default,
        ),
        length_entry(minimum, maximum),
        entry(
            "preset",
            LABELS["preset"],
            "choice",
            choices=_preset_choices(),
            default=NO_PRESET_ID,
        ),
        _words_entry("motion", MOTION_PHRASE_MAX),
        _words_entry("prompt", PROMPT_MAX, group="advanced"),
        _words_entry("negative", PROMPT_MAX, group="advanced"),
        _seed_entry(),
        entry("smooth", LABELS["smooth"], "toggle", default=True, group="advanced"),
        *finishing_entries(),
    ]


def finishing_entries() -> list[dict[str, Any]]:
    """VIDEO-13-CONTROLS: smoothing method and factor, upscale and Deflicker, from the table the PC's panel uses."""

    def choices(table: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
        return [choice_entry(key, label) for key, label in table]

    return [
        entry(
            "smooth_method",
            LABELS["smooth_method"],
            "choice",
            choices=choices(SMOOTH_METHOD_CHOICES),
            default=DEFAULT_SMOOTH_METHOD,
            group="advanced",
        ),
        entry(
            "smooth_factor",
            LABELS["smooth_factor"],
            "choice",
            choices=choices(SMOOTH_FACTOR_CHOICES),
            default=DEFAULT_SMOOTH_FACTOR,
            group="advanced",
        ),
        entry(
            "upscale",
            LABELS["upscale"],
            "choice",
            choices=choices(UPSCALE_CHOICES),
            default=DEFAULT_UPSCALE,
            group="advanced",
        ),
        entry(
            "deflicker",
            LABELS["deflicker"],
            "toggle",
            default=DEFAULT_DEFLICKER,
            group="advanced",
        ),
        entry(
            "deflicker_direction",
            LABELS["deflicker_direction"],
            "choice",
            choices=choices(DIRECTION_CHOICES),
            default=DIRECTION_AUTO,
            group="advanced",
        ),
        # Blank = the node's own default; a value only counts while its pass is on.
        *(
            entry(
                key,
                label,
                "number",
                minimum=low,
                maximum=high,
                step=step,
                help=f"Blank keeps the pass's own value ({default:g}).",
                group="advanced",
            )
            for key, label, low, high, step, default in NUMBER_KNOBS
        ),
    ]


def rerun_set() -> list[dict[str, Any]]:
    return [
        entry("preset", LABELS["preset"], "choice", choices=_preset_choices()),
        length_entry(0.5, DURATION_MAX_SECONDS),
        _words_entry("motion", MOTION_PHRASE_MAX),
        _words_entry("prompt", PROMPT_MAX, group="advanced"),
        _words_entry("negative", PROMPT_MAX, group="advanced"),
        _seed_entry(),
        entry("more_motion", LABELS["more_motion"], "toggle", default=False),
        entry("less_motion", LABELS["less_motion"], "toggle", default=False),
    ]


def published_sets() -> list[dict[str, Any]]:
    """The sets of the ``settings`` section: what a form drawn while the PC is away offers. An engine that needs a
    tick, or "Show experimental", is chosen only in the clip lab, which reads the ``engines`` section."""

    catalog = engine_catalog()
    offline = [
        item
        for item in catalog.engines
        if item.entry["attest"] is None and not item.entry["needs_show_experimental"]
    ]
    found = [
        setting_set("rerun_clip", rerun_set(), version=SETTINGS_VERSION, action="rerun_clip"),
        continue_set(length_entry(0.5, DURATION_MAX_SECONDS), version=SETTINGS_VERSION),
    ]
    if offline and catalog.default is not None:
        settings = make_video_set(
            offline,
            catalog.default.workflow_id,
            min(item.entry["length"]["min_s"] for item in offline),
            max(item.entry["length"]["max_s"] for item in offline),
        )
        found.insert(
            0, setting_set("make_video", settings, version=SETTINGS_VERSION, action="make_video")
        )
    return found


# -- validation --------------------------------------------------------------------------------------------------------


def checked(
    action: str,
    settings: list[dict[str, Any]],
    values: Mapping[str, Any],
    version: int | None,
    workflow_id: str,
) -> tuple[dict[str, Any], frozenset[str]]:
    """``(values to apply, keys clamped)``, with the tick an engine needs checked against its current sentence."""

    needed = declared_attestation(workflow_id)
    given = dict(values)
    stated = given.pop(TICK_VERSION, None)
    if needed is None:
        given.pop(TICK, None)
    else:
        settings = [*settings, _tick_entry(needed.version, needed.text)]
    found = setting_set(action, settings, version=SETTINGS_VERSION, action=action)
    try:
        if needed is not None and stated != needed.version:
            raise SettingError("attest_required")
        outcome = validate_settings(found, given, version)
    except SettingError as refused:
        shown = None
        if refused.code == "attest_required" and needed is not None:
            shown = setting_set(
                action,
                [_tick_entry(needed.version, needed.text)],
                version=SETTINGS_VERSION,
                action=action,
            )
        raise ActionRefused(refused.code, settings=shown) from refused
    applied = {key: item for key, item in outcome.values.items() if key != TICK}
    return applied, outcome.clamped


def arms(
    action: str, options: ActionInput, helpers: Sequence[Mapping[str, Any]] = ()
) -> tuple[str, list[dict[str, Any]]]:
    """``(the varied key or "", one value mapping per clip)``. ``helpers``: the slots a helper variable starts from
    when the phone said nothing about helpers."""

    base = dict(options.settings)
    if options.variants is None:
        return "", [base]
    key, values = options.variants
    if key not in VARY.get(action, ()):
        raise ActionRefused("setting_unknown")
    if key in VARIED_LABELS:
        return key, helper_arms(action, base, key, values, helpers, SETTINGS_VERSION)
    return key, [{**base, key: value} for value in values]


__all__ = [
    "LABELS",
    "RECIPE_FORM_VERSION",
    "SETTINGS_VERSION",
    "TICK",
    "TICK_VERSION",
    "VARY",
    "arms",
    "checked",
    "length_entry",
    "make_video_set",
    "preset_label",
    "published_sets",
    "rerun_set",
]
