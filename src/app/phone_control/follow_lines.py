"""PHONE-MOTION PM-3: the summary lines and warnings of Follow a movement, worded from what was prepared."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from src.app.phone_control.clip_assembly import short
from src.app.phone_control.sections_follow import FRAME_AT
from src.pipeline.policy_warnings import PolicyWarning
from src.review.clip_frames import SOURCE_RECORDED
from src.video.follow_clip import ALIGN_FIT, ALIGN_NONE, FollowPrepared
from src.video.motion_alignment_support import OUTCOME_ALIGNED, fallback_warning

if TYPE_CHECKING:
    from src.app.phone_control.follow import _Ask, _Done

#: With a setting picture: the clip starts from a new picture, so nothing can be lined up yet.
LINED_LATER = "It is lined up with the new picture when that is ready."
_ESTIMATE = "Takes about 7 minutes a clip on the GPU (an estimate)."


def start_line(ask: _Ask, done: _Done) -> str:
    still = done.still
    how = (
        ""
        if still is None or still.source == SOURCE_RECORDED
        else ", decoded from the published video"
    )
    if ask.pick == FRAME_AT and ask.frame_s is not None:
        return f"Starts from the frame at {ask.frame_s:.2f} s of the clip{how}."
    return f"Starts from the clip's last frame{how}."


def estimate(prepared: FollowPrepared) -> str:
    if prepared.whole is None:
        return _ESTIMATE
    parts = len(prepared.whole.segments)
    return (
        f"{parts} parts: about {7 * parts} minutes on the GPU if each takes about 7 minutes "
        "(a guess; a long clip has not been timed)."
    )


def whole_line(prepared: FollowPrepared, ask: _Ask) -> str:
    plan = prepared.whole
    assert plan is not None
    blend = (
        f" with a {ask.blend}-frame blend at each join" if ask.blend else ", joined with a hard cut"
    )
    return (
        f"Follows the whole movement: {plan.total_seconds:.1f} s in {len(plan.segments)} parts, "
        f"each started from the last frame of the one before and re-anchored on your picture{blend}."
    )


def long_warnings(prepared: FollowPrepared, ask: _Ask) -> tuple[PolicyWarning, ...]:
    if prepared.whole is None or not prepared.whole.advisory:
        return ()
    return (PolicyWarning("follow_whole_long", "whole_driver", prepared.whole.advisory, ""),)


def movement_line(prepared: FollowPrepared, name: str) -> str:
    used, whole = prepared.used_seconds, prepared.movement_seconds
    if whole is None:
        return f"Movement: {short(name)}, {used:.1f} s of it."
    if used < whole - 0.05:
        return f"Movement: {short(name)}. Uses the first {used:.1f} s of {whole:.1f} s."
    return f"Movement: {short(name)}. Uses all {whole:.1f} s."


def fit_line(prepared: FollowPrepared) -> str:
    if prepared.align == ALIGN_NONE:
        return "Not lined up, as you chose: the movement keeps its own framing."
    if prepared.outcome not in ("", OUTCOME_ALIGNED):
        why = prepared.outcome_reason or "It could not be done."
        return f"Not lined up, so the movement keeps its own framing. {why}"
    line = prepared.fit_line or "Lined up."
    if prepared.mirror_closer:
        line += " Mirrored would be closer: do that on the PC."
    return line


def fit_warnings(prepared: FollowPrepared) -> tuple[PolicyWarning, ...]:
    found: list[PolicyWarning] = []
    if prepared.align == ALIGN_FIT and prepared.outcome not in ("", OUTCOME_ALIGNED):
        warning = fallback_warning(prepared.outcome, prepared.outcome_reason)
        found.append(replace(warning, fix=""))  # the desktop's advice does not apply on the phone
    if prepared.faces:
        found.append(
            PolicyWarning(
                "follow_fit_less_exact",
                "alignment",
                "The lining up used faces, so it is less exact than one from body points.",
                "",
            )
        )
    for text in prepared.fit_warnings[:3]:
        words = " ".join(str(text).split())[:300]
        if words:
            found.append(PolicyWarning("follow_fit_note", "alignment", words, ""))
    return tuple(found)
