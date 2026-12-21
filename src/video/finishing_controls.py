"""VIDEO-13-CONTROLS: the finishing choices of RelayVSR upscale, FILM smoothing and Deflicker, for both screens.

The PC Video Workflow tab and the phone's Make clip sheet build the job's ``finishing`` and ``interpolation``
fields through these functions, so the two screens name, default and limit the choices the same way. Nothing here
runs a pass: it only writes the form fields the job already takes (VIDEO-13A).

Every default is "nothing chosen": a job that does not touch a control builds exactly the fields it built before
(smoothing on is ``{"enabled": True}`` with no method and no factor; no upscale and no deflicker add no key).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from src.video.clip_finishing import UPSCALE_RELAYVSR, UPSCALE_SEEDVR2
from src.video.comfy_finishing_passes import (
    DEFLICKER_STRENGTH,
    DEFLICKER_STRENGTH_RANGE,
    DEFLICKER_THRESHOLD,
    DEFLICKER_THRESHOLD_RANGE,
    DETAIL_RANGE,
    FILM_METHOD,
    RELAYVSR_DETAIL,
    checked_deflicker,
    checked_detail,
)
from src.video.rife_runtime import SUPPORTED_RIFE_MULTIPLIERS, get_rife_multiplier_validation_error

RIFE_METHOD: Final = "rife"
UPSCALE_OFF: Final = "off"
FACTOR_AUTO: Final = "auto"

#: ``(value, label)`` pairs, the first being the default.
UPSCALE_CHOICES: Final = (
    (UPSCALE_OFF, "Off"),
    (UPSCALE_SEEDVR2, "SeedVR2 ×2"),
    (UPSCALE_RELAYVSR, "RelayVSR ×2 (experimental)"),
)
SMOOTH_METHOD_CHOICES: Final = (
    (RIFE_METHOD, "RIFE"),
    (FILM_METHOD, "FILM (experimental)"),
)
SMOOTH_FACTOR_CHOICES: Final = (
    (FACTOR_AUTO, "Automatic"),
    *((str(factor), f"×{factor}") for factor in sorted(SUPPORTED_RIFE_MULTIPLIERS)),
)

DEFAULT_UPSCALE: Final = UPSCALE_OFF
DEFAULT_SMOOTH_METHOD: Final = RIFE_METHOD
DEFAULT_SMOOTH_FACTOR: Final = FACTOR_AUTO
DEFAULT_DEFLICKER: Final = False
DIRECTION_AUTO: Final = "auto"
DIRECTION_CHOICES: Final = (
    (DIRECTION_AUTO, "Automatic (both ways)"),
    ("forward", "Forward only (faster)"),
    ("bidirectional", "Both ways"),
)

#: VIDEO-13-JOB-INPUTS: ``(form key, label, minimum, maximum, step, default)`` of the number knobs, in the order both
#: screens show them. Blank means "not chosen": the job then uses the node's default, shown here as ``default``.
#: Ranges are the nodes' own (ComfyUI 0.48.2 VSRDecode and VideoDeflicker). RelayVSR has no scale knob: the
#: model file fixes the 2x.
NUMBER_KNOBS: Final = (
    ("upscale_detail", "RelayVSR detail", DETAIL_RANGE[0], DETAIL_RANGE[1], 0.01, RELAYVSR_DETAIL),
    (
        "deflicker_strength",
        "Deflicker strength",
        DEFLICKER_STRENGTH_RANGE[0],
        DEFLICKER_STRENGTH_RANGE[1],
        0.1,
        DEFLICKER_STRENGTH,
    ),
    (
        "deflicker_threshold",
        "Deflicker threshold",
        DEFLICKER_THRESHOLD_RANGE[0],
        DEFLICKER_THRESHOLD_RANGE[1],
        0.01,
        DEFLICKER_THRESHOLD,
    ),
)


#: Every key ``finishing_block`` takes in ``knobs``, and the default each number knob's pass uses.
KNOB_KEYS: Final = (*(row[0] for row in NUMBER_KNOBS), "deflicker_direction")
NUMBER_KNOB_DEFAULTS: Final = {row[0]: row[5] for row in NUMBER_KNOBS}
NUMBER_KNOB_RANGES: Final = {row[0]: (row[2], row[3]) for row in NUMBER_KNOBS}

#: RECIPE-FINISHING-KEYS: the finishing keys a clip recipe may hold besides the smoothing method and factor. Each is
#: kept only when it differs from its default, and the planner and both screens read this list, not their own.
RECIPE_FINISHING_KEYS: Final = (
    "upscale",
    "deflicker",
    "deflicker_direction",
    *(row[0] for row in NUMBER_KNOBS),
)

#: The choice keys (recipe/form key -> ``(value, label)`` pairs, the first being the default) and their defaults.
CHOICE_TABLES: Final = {
    "smooth_method": SMOOTH_METHOD_CHOICES,
    "smooth_factor": SMOOTH_FACTOR_CHOICES,
    "upscale": UPSCALE_CHOICES,
    "deflicker_direction": DIRECTION_CHOICES,
}
CHOICE_DEFAULTS: Final = {key: table[0][0] for key, table in CHOICE_TABLES.items()}

#: How each finishing key is named to a person, on the phone's sheets and in the PC's recipe messages.
FINISHING_LABELS: Final = {
    "smooth_method": "Smoothing method",
    "smooth_factor": "Smoothing factor",
    "upscale": "Upscale",
    "deflicker": "Deflicker",
    "deflicker_direction": "Deflicker direction",
    **{row[0]: row[1] for row in NUMBER_KNOBS},
}


def knob_value(key: str, value: Any) -> float | None:
    """A number knob's value as a number inside the node's range, or ``None`` for anything else (text, a bool, NaN)."""

    if key not in NUMBER_KNOB_RANGES or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    low, high = NUMBER_KNOB_RANGES[key]
    return number if low <= number <= high else None


def _one_of(value: Any, choices: tuple[tuple[str, str], ...], what: str) -> str:
    text = str(value if value not in (None, "") else choices[0][0]).strip().lower()
    if text not in {key for key, _label in choices}:
        raise ValueError(f"Unknown {what} {text!r} (expected {', '.join(k for k, _ in choices)})")
    return text


def interpolation_block(
    smooth: bool,
    method: Any = DEFAULT_SMOOTH_METHOD,
    factor: Any = DEFAULT_SMOOTH_FACTOR,
) -> dict[str, Any] | None:
    """The form's ``interpolation`` block, or ``None`` when smoothing is off (the key is then left out).

    Raises ``ValueError`` for a method or factor the job would refuse (the existing RIFE factor limits).
    """

    if not smooth:
        return None
    chosen = _one_of(method, SMOOTH_METHOD_CHOICES, "smoothing method")
    number = _one_of(factor, SMOOTH_FACTOR_CHOICES, "smoothing factor")
    block: dict[str, Any] = {"enabled": True}
    if chosen != RIFE_METHOD:
        block["method"] = chosen
    if number != FACTOR_AUTO:
        error = get_rife_multiplier_validation_error(int(number))
        if error:
            raise ValueError(error)
        block["multiplier"] = int(number)
    return block


def finishing_block(
    upscale: Any = DEFAULT_UPSCALE,
    deflicker: bool = DEFAULT_DEFLICKER,
    base: Mapping[str, Any] | None = None,
    knobs: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The form's ``finishing`` block: ``base`` (loop and trim) plus the upscale and deflicker choices, or ``None``.

    ``knobs`` are the optional number choices (``upscale_detail``, ``deflicker_strength``, ``deflicker_threshold``)
    and ``deflicker_direction``; a blank or automatic one adds no key, and one for a pass that is off is ignored.
    Raises ``ValueError`` for a value outside the node's range.
    """

    block: dict[str, Any] = dict(base or {})
    chosen = _one_of(upscale, UPSCALE_CHOICES, "upscale")
    if chosen != UPSCALE_OFF:
        block["upscale"] = True
        if chosen == UPSCALE_RELAYVSR:
            block["upscale_method"] = UPSCALE_RELAYVSR  # SeedVR2 stays the unnamed default
    if deflicker:
        block["deflicker"] = True
    knobs = knobs or {}
    if chosen == UPSCALE_RELAYVSR:
        detail = checked_detail(knobs.get("upscale_detail"))
        if detail is not None:
            block["upscale_detail"] = detail
    if deflicker:
        direction = knobs.get("deflicker_direction")
        given = checked_deflicker(
            {
                "strength": knobs.get("deflicker_strength"),
                "threshold": knobs.get("deflicker_threshold"),
                "direction": None if direction == DIRECTION_AUTO else direction,
            }
        )
        for key, value in given.items():
            block[f"deflicker_{key}"] = value
    return block or None


def controls_form_fields(
    *,
    smooth: bool = True,
    smooth_method: Any = DEFAULT_SMOOTH_METHOD,
    smooth_factor: Any = DEFAULT_SMOOTH_FACTOR,
    upscale: Any = DEFAULT_UPSCALE,
    deflicker: bool = DEFAULT_DEFLICKER,
    finishing_base: Mapping[str, Any] | None = None,
    knobs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The job form's ``interpolation`` and ``finishing`` keys (each only when something is chosen)."""

    fields: dict[str, Any] = {}
    interpolation = interpolation_block(smooth, smooth_method, smooth_factor)
    if interpolation is not None:
        fields["interpolation"] = interpolation
    finishing = finishing_block(upscale, deflicker, finishing_base, knobs)
    if finishing is not None:
        fields["finishing"] = finishing
    return fields


def upscale_choice_of(finishing: Any) -> str:
    """The upscale choice a saved or frozen ``finishing`` block stands for."""

    if not isinstance(finishing, Mapping) or not finishing.get("upscale"):
        return UPSCALE_OFF
    method = str(finishing.get("upscale_method") or "").strip().lower()
    return UPSCALE_RELAYVSR if method == UPSCALE_RELAYVSR else UPSCALE_SEEDVR2


__all__ = [
    "DEFAULT_DEFLICKER",
    "DEFAULT_SMOOTH_FACTOR",
    "DEFAULT_SMOOTH_METHOD",
    "DEFAULT_UPSCALE",
    "DIRECTION_AUTO",
    "DIRECTION_CHOICES",
    "FACTOR_AUTO",
    "RIFE_METHOD",
    "CHOICE_DEFAULTS",
    "CHOICE_TABLES",
    "FINISHING_LABELS",
    "KNOB_KEYS",
    "NUMBER_KNOBS",
    "NUMBER_KNOB_RANGES",
    "RECIPE_FINISHING_KEYS",
    "NUMBER_KNOB_DEFAULTS",
    "SMOOTH_FACTOR_CHOICES",
    "SMOOTH_METHOD_CHOICES",
    "UPSCALE_CHOICES",
    "UPSCALE_OFF",
    "controls_form_fields",
    "finishing_block",
    "interpolation_block",
    "knob_value",
    "upscale_choice_of",
]
