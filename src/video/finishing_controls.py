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
from src.video.comfy_finishing_passes import FILM_METHOD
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
) -> dict[str, Any] | None:
    """The form's ``finishing`` block: ``base`` (loop and trim) plus the upscale and deflicker choices, or ``None``."""

    block: dict[str, Any] = dict(base or {})
    chosen = _one_of(upscale, UPSCALE_CHOICES, "upscale")
    if chosen != UPSCALE_OFF:
        block["upscale"] = True
        if chosen == UPSCALE_RELAYVSR:
            block["upscale_method"] = UPSCALE_RELAYVSR  # SeedVR2 stays the unnamed default
    if deflicker:
        block["deflicker"] = True
    return block or None


def controls_form_fields(
    *,
    smooth: bool = True,
    smooth_method: Any = DEFAULT_SMOOTH_METHOD,
    smooth_factor: Any = DEFAULT_SMOOTH_FACTOR,
    upscale: Any = DEFAULT_UPSCALE,
    deflicker: bool = DEFAULT_DEFLICKER,
    finishing_base: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The job form's ``interpolation`` and ``finishing`` keys (each only when something is chosen)."""

    fields: dict[str, Any] = {}
    interpolation = interpolation_block(smooth, smooth_method, smooth_factor)
    if interpolation is not None:
        fields["interpolation"] = interpolation
    finishing = finishing_block(upscale, deflicker, finishing_base)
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
    "FACTOR_AUTO",
    "RIFE_METHOD",
    "SMOOTH_FACTOR_CHOICES",
    "SMOOTH_METHOD_CHOICES",
    "UPSCALE_CHOICES",
    "UPSCALE_OFF",
    "controls_form_fields",
    "finishing_block",
    "interpolation_block",
    "upscale_choice_of",
]
