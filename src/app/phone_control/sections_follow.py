"""PHONE-MOTION PM-3: the ``follow_engine`` catalog section and the settings set of ``follow_motion``.

The engine is not a setting: it is the Follow a driving video picker's default (``video.follow_clip.follow_engine``).
Driving engines stay out of the ``engines`` section, because an older page would treat one as prompt-only; this section is
the one place the phone learns which engine a follow runs on, its warnings and its length. It is published only to a
gateway that lists ``follow_motion`` and only while the application has such an engine (``{"engine": null}`` tells the
phone to offer nothing). Pure: no path, no media, nothing queued.
"""

from __future__ import annotations

from typing import Any, Final

from src.app.phone_control import follow_finishing
from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.plan import Section
from src.utils import review_gateway_flags as gateway_flags
from src.video.driver_intent import DEFAULT_DRIVER_PROMPT
from src.video.follow_clip import (
    ALIGN_FIT,
    ALIGN_NONE,
    FollowEngine,
    pose_cache_offered,
    whole_driver_offered,
)
from src.video.motion_presets import NO_PRESET_ID, NO_PRESET_LABEL, PRESETS
from src.video.motion_rerun import PROMPT_MAX, SEED_RANDOM
from src.video.pose_cache_default import pose_cache_default
from src.video.whole_driver_plan import MAX_JOIN_BLEND_FRAMES

ACTION: Final = "follow_motion"
#: The gateway feature the section and the action need.
FEATURE: Final = gateway_flags.FOLLOW_MOTION
#: Raise only when a key below is removed or changes meaning.
SETTINGS_VERSION: Final = 1
MAX_ID: Final = 120
ALIGN_LABELS: Final = {ALIGN_FIT: "Fit to your picture", ALIGN_NONE: "Not lined up"}
FRAME_LAST: Final = "last"
FRAME_AT: Final = "at"
FRAME_LABELS: Final = {FRAME_LAST: "Last frame", FRAME_AT: "This frame"}
#: What variants may differ in (design 5.4).  The whole-driver, join-blend and pose-cache choices are never varied.
VARY: Final = ("motion_asset", "align", "preset", "seed")
#: ANIM-LONG: the keys that exist only on an engine with a continuation (``whole_driver``, ``join_blend``) or a pose
#: cache version (``pose_cache``).  Adding them leaves ``SETTINGS_VERSION`` as it is: nothing was removed or changed.
KEY_WHOLE_DRIVER: Final = "whole_driver"
KEY_JOIN_BLEND: Final = "join_blend"
KEY_POSE_CACHE: Final = "pose_cache"
MAX_FRAME_S: Final = 86400


def follow_set(engine: FollowEngine) -> dict[str, Any]:
    """The descriptor set of ``follow_motion``, from the engine's own bounds."""

    policy = engine.policy
    presets = [choice_entry(NO_PRESET_ID, NO_PRESET_LABEL)] + [
        choice_entry(preset.preset_id, preset.label) for preset in PRESETS
    ]
    settings = [
        entry(
            "motion_asset", "Movement", "text", max_length=MAX_ID, help="A movement from the list."
        ),
        entry("motion_sha256", "Movement digest", "text", max_length=64, group="advanced"),
        entry(
            "align",
            "Line up",
            "choice",
            choices=[choice_entry(key, label) for key, label in ALIGN_LABELS.items()],
            default=ALIGN_FIT,
            help="Fit moves and sizes the movement over your picture. Never mirrored.",
        ),
        entry(
            "frame",
            "Start picture",
            "choice",
            choices=[choice_entry(key, label) for key, label in FRAME_LABELS.items()],
            default=FRAME_LAST,
            help="For a clip: which frame starts the new one.",
        ),
        entry(
            "frame_s",
            "Frame at",
            "number",
            minimum=0,
            maximum=MAX_FRAME_S,
            step=0.001,
            unit="s",
            group="advanced",
        ),
        entry(
            "duration_seconds",
            "Length",
            "number",
            minimum=policy.seconds(policy.minimum),
            maximum=policy.seconds(policy.maximum),
            step=0.1,
            unit="s",
            help="Empty: the whole movement, up to the engine's longest.",
        ),
        entry(
            "prompt",
            "Appearance words",
            "text",
            max_length=PROMPT_MAX,
            help=f"Empty sends: {DEFAULT_DRIVER_PROMPT}",
        ),
        entry("preset", "Motion preset", "choice", choices=presets, default=NO_PRESET_ID),
        {**entry("seed", "Seed", "seed", default=SEED_RANDOM), "default_label": "New"},
        entry("smooth", "Smooth playback", "toggle", default=True, group="advanced"),
    ]
    if whole_driver_offered(engine):
        settings += [
            entry(
                KEY_WHOLE_DRIVER,
                "Follow the whole movement",
                "toggle",
                default=False,
                help="Follow the movement up to about 20 s in parts, each re-anchored on your picture. "
                "Replaces Length.",
            ),
            entry(
                KEY_JOIN_BLEND,
                "Blend across joins",
                "number",
                minimum=0,
                maximum=MAX_JOIN_BLEND_FRAMES,
                step=1,
                unit="frames",
                default=0,
                group="advanced",
                help="Only with Follow the whole movement. 0 is a hard cut.",
            ),
        ]
    if pose_cache_offered(engine):
        settings.append(
            entry(
                KEY_POSE_CACHE,
                "Pose cache",
                "toggle",
                default=pose_cache_default(),
                group="advanced",
                help="Works out the movement part of each step once and reuses it: faster, but needs about 32 GB of free RAM.",
            )
        )
    settings += follow_finishing.entries(engine.spec)
    return setting_set(ACTION, settings, version=SETTINGS_VERSION, action=ACTION)


def engine_length(engine: FollowEngine) -> dict[str, Any]:
    policy = engine.policy
    return {
        "min_s": policy.seconds(policy.minimum),
        "max_s": policy.seconds(policy.maximum),
        "default_s": policy.seconds(policy.default),
        "fps": policy.fps,
    }


def engine_warnings(engine: FollowEngine) -> list[str]:
    titles = (
        " ".join(str(item.get("title") or "").split())[:200]
        for item in engine.record.get("policy_warnings") or ()
    )
    return [title for title in titles if title][:6]


def follow_engine_section(engine: FollowEngine | None) -> Section:
    """``{"engine": {...}}`` for the follow engine, or ``{"engine": null}`` when there is none."""

    if engine is None:
        return Section("follow_engine", {"engine": None})
    return Section(
        "follow_engine",
        {
            "engine": {
                "id": engine.workflow_id,
                "version": engine.workflow_version,
                "label": " ".join(engine.label.replace("\\", " ").replace("/", " ").split())[:80],
                "experimental": bool(engine.record.get("experimental")),
                "warnings": engine_warnings(engine),
                "length": engine_length(engine),
                "align_supported": engine.aligns,
                "default_prompt": DEFAULT_DRIVER_PROMPT,
                "motion_presets": [
                    {"id": preset.preset_id, "version": preset.version, "label": preset.label}
                    for preset in PRESETS
                ],
            }
        },
    )


__all__ = [
    "ACTION",
    "ALIGN_LABELS",
    "FEATURE",
    "FRAME_AT",
    "FRAME_LABELS",
    "FRAME_LAST",
    "KEY_JOIN_BLEND",
    "KEY_POSE_CACHE",
    "KEY_WHOLE_DRIVER",
    "SETTINGS_VERSION",
    "VARY",
    "engine_length",
    "engine_warnings",
    "follow_engine_section",
    "follow_set",
]
