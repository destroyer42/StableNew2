"""ANIMATE2-FINISH-LEFT: the finishing choices of Follow a movement, the ones the PC's Finish fold offers.

``follow_motion`` takes the Make a clip keys (smoothing method and factor, upscale, Deflicker and its knobs). The set
lists them only for an engine that saves its frames, so the phone page offers the boxes only where the PC takes them:
an older PC lists none and the page shows none. The job fields come from ``video.finishing_controls``, as on the PC, so
the defaults are the PC's and a request that chooses nothing builds the job it always built.

What the job would refuse is refused here in words, before the movement is prepared: the builder's own refusal would
reach the phone without its reason.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from src.app.review_gateway_protocol import scrub_text
from src.pipeline.policy_warnings import PolicyWarning
from src.video.comfy_finishing_passes import (
    DEFLICKER_PASS,
    FILM_METHOD,
    FILM_PASS,
    RELAYVSR_PASS,
    configured_pass_issues,
    form_pass_warnings,
)
from src.video.finishing_controls import (
    DEFAULT_DEFLICKER,
    DEFAULT_SMOOTH_FACTOR,
    DEFAULT_SMOOTH_METHOD,
    DEFAULT_UPSCALE,
    KNOB_KEYS,
    NUMBER_KNOB_DEFAULTS,
    controls_form_fields,
)
from src.video.follow_clip import FollowEngine
from src.video.frames_out import frames_output_fps
from src.video.seedvr2_upscale import configured_upscale_issues, upscale_warning
from src.video.workflow_catalog_animate2_frames import frames_variant

#: ``smooth`` is the engine set's own toggle; these come beside it.
KEYS: Final = ("smooth_method", "smooth_factor", "upscale", "deflicker", *KNOB_KEYS)
_DEFAULTS: Final = {
    "smooth_method": DEFAULT_SMOOTH_METHOD,
    "smooth_factor": DEFAULT_SMOOTH_FACTOR,
    "upscale": DEFAULT_UPSCALE,
    "deflicker": DEFAULT_DEFLICKER,
    "deflicker_direction": "auto",
}
WHOLE: Final = (
    "Upscale and Deflicker apply to single clips. Turn them off to follow the whole movement."
)
WHOLE_FILM: Final = (
    "FILM smoothing applies to single clips. Choose RIFE to follow the whole movement."
)
#: A settings hint's own bound.
_HINT_MAX: Final = 200


def entries(spec: Any) -> list[dict[str, Any]]:
    """The finishing entries of the ``follow_motion`` set; none for an engine that saves no frames."""

    from src.app.phone_control.clip_sets import finishing_entries  # clip_sets imports back here

    return finishing_entries() if _saves_frames(spec) else []


def _saves_frames(spec: Any) -> bool:
    """Whether the passes can run: the engine saves its frames, or has a version that does (``frames_engine``)."""

    if frames_output_fps(spec) is not None:
        return True
    found = (str(getattr(spec, "workflow_id", "")), str(getattr(spec, "workflow_version", "")))
    return frames_variant(*found) is not None


def fields(values: Mapping[str, Any]) -> dict[str, Any]:
    """The form's ``interpolation`` and ``finishing`` keys for checked ``values``. ``ValueError`` outside a range."""

    return controls_form_fields(
        smooth=bool(values.get("smooth", True)),
        smooth_method=values.get("smooth_method", DEFAULT_SMOOTH_METHOD),
        smooth_factor=values.get("smooth_factor", DEFAULT_SMOOTH_FACTOR),
        upscale=values.get("upscale", DEFAULT_UPSCALE),
        deflicker=bool(values.get("deflicker", DEFAULT_DEFLICKER)),
        knobs={key: values[key] for key in KNOB_KEYS if key in values},
    )


def refusal(spec: Any, values: Mapping[str, Any], *, whole: bool) -> str:
    """Why these choices cannot be queued on this PC, in words without a path, or ``""``."""

    try:
        form = fields(values)
    except ValueError as wrong:
        return _words(str(wrong))
    finishing = form.get("finishing") or {}
    film = (form.get("interpolation") or {}).get("method") == FILM_METHOD
    if not finishing and not film:
        return ""
    if whole:
        return WHOLE if finishing else WHOLE_FILM
    if not _saves_frames(spec):
        from src.app.phone_control import clip_again  # the same words as Again with changes

        return clip_again.NEEDS_FRAMES.format(label="This engine")
    wanted = []
    if finishing.get("upscale"):
        relay = finishing.get("upscale_method") == "relayvsr"
        wanted.append(RELAYVSR_PASS if relay else None)
    if finishing.get("deflicker"):
        wanted.append(DEFLICKER_PASS)
    if film:
        wanted.append(FILM_PASS)
    for chosen in wanted:
        issues = configured_upscale_issues() if chosen is None else configured_pass_issues(chosen)
        if issues:
            title = "SeedVR2 upscale" if chosen is None else chosen.title
            return _words(f"Turn off the {title}: the PC cannot run it. {'; '.join(issues)}")
    return ""


def shown(
    values: Mapping[str, Any], sent: frozenset[str]
) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """The summary's ``(shown, was)`` for the finishing keys the phone sent."""

    from src.app.phone_control.clip_again import said

    found: dict[str, str] = {}
    was: dict[str, tuple[str, str]] = {}
    for key in KEYS:
        if key not in sent:
            continue
        default = NUMBER_KNOB_DEFAULTS.get(key, _DEFAULTS.get(key))
        found[key] = said(key, values[key])
        was[key] = (said(key, default), "")
    return found, was


def warnings(values: Mapping[str, Any]) -> tuple[PolicyWarning, ...]:
    """What Queue on this summary accepts for the passes chosen."""

    form = fields(values)
    found = list(form_pass_warnings(form))
    finishing = form.get("finishing") or {}
    if finishing.get("upscale") and finishing.get("upscale_method") != "relayvsr":
        found.append(upscale_warning())
    return tuple(found)


def needs_frames(values: Mapping[str, Any]) -> bool:
    """Whether a chosen pass reads saved frames: every one but plain RIFE smoothing."""

    form = fields(values)
    return bool(form.get("finishing")) or (
        (form.get("interpolation") or {}).get("method") == FILM_METHOD
    )


def frames_engine(video: Any, engine: FollowEngine) -> FollowEngine:
    """``engine`` as its version that saves frames, or itself when it has none. The movement is prepared for the version
    that runs: a preparation is bound to it."""

    from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort

    variant = frames_variant(engine.workflow_id, engine.workflow_version)
    if variant is None:
        return engine
    return FollowEngine(
        video.workflow_record(*variant),
        DefaultWorkflowRegistryPort().get(*variant),
        engine.policy,
        engine.reason,
    )


def identity(values: Mapping[str, Any]) -> tuple[str, ...]:
    """What tells two requests apart; empty when nothing is chosen, so those keep the identity they had."""

    form = fields(values)
    finishing = form.get("finishing") or {}
    interpolation = {k: v for k, v in (form.get("interpolation") or {}).items() if k != "enabled"}
    chosen = {**interpolation, **finishing}
    return (f"finishing={sorted(chosen.items())}",) if chosen else ()


def _words(text: str) -> str:
    return " ".join(scrub_text(text, 600).replace("\\", " ").replace("/", " ").split())[:_HINT_MAX]


__all__ = [
    "KEYS",
    "frames_engine",
    "needs_frames",
    "WHOLE",
    "WHOLE_FILM",
    "entries",
    "fields",
    "identity",
    "refusal",
    "shown",
    "warnings",
]
