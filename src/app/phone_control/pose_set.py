"""REFPACK-POSE-SET: the ``pose_set`` control and section - the phone asks the PC to draw the pinned OpenPose set.

The PC's "Make pose set" dialog and this control call the same ``pose_set_service.make_pose_set``, which puts any choice
in the set's canonical order, so the same choice makes byte-identical files from either. Nothing is queued, no GPU or
backend is used, and nothing outside ``models/OpenPose/app_made`` changes. The control is made with ``prepare`` and
``confirm``. Applying is idempotent by the receipt id for the files (a replay finds the same pictures present and
rewrites none), though its counts then say "already there".

The read-only ``pose_set`` section tells the phone the bodies and head angles it may ask for, and which of the set's
pictures the library holds, so its picker offers only what the PC can draw and marks what is made. Only closed ids and
fixed labels leave the PC: no path, file name or folder.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.review_gateway_protocol import ControlRequest
from src.conditioning import pose_draw, pose_set_service
from src.conditioning.openpose_library import OpenPoseInputError
from src.utils import review_gateway_flags as gateway_flags

#: The gateway feature that takes the control and the section; an older gateway is sent neither.
POSE_SET_FEATURE = gateway_flags.POSE_SET
SECTION = "pose_set"
BUILD_SECONDS = 30.0
#: The most library pictures the section names (the set is 90 a size).
MAX_IN_LIBRARY = 400
_PARAMS = frozenset({"bodies", "angles", "size"})
_STEM = re.compile(r"app_made/refpack_([a-z0-9_]{3,64})\.png")


def angle_ids() -> dict[str, tuple[int, int]]:
    return {pose_draw.angle_id(yaw, pitch): (yaw, pitch) for yaw, pitch in pose_draw.ANGLES}


def _texts(value: Any, allowed: Mapping[str, Any]) -> list[str] | None:
    """A list of known ids, or ``None`` for the whole set (member absent)."""

    if value is None:
        return None
    if not isinstance(value, list) or not 1 <= len(value) <= len(allowed):
        raise ActionRefused("setting_invalid")
    if any(not isinstance(item, str) or item not in allowed for item in value):
        raise ActionRefused("setting_invalid")
    return list(value)


def choice_of(params: Mapping[str, Any]) -> pose_draw.PoseSelection:
    """The checked, canonical choice a request names; raises ``ActionRefused`` for anything outside the set."""

    if set(params) - _PARAMS:
        raise ActionRefused("setting_unknown")
    angles = angle_ids()
    bodies = _texts(params.get("bodies"), pose_draw.BODIES)
    picked = _texts(params.get("angles"), angles)
    size = params.get("size", pose_draw.DEFAULT_SIZE)
    if (
        not isinstance(size, list | tuple)
        or len(size) != 2
        or any(type(side) is not int for side in size)
    ):
        raise ActionRefused("setting_invalid")
    try:
        return pose_draw.selection(
            bodies, None if picked is None else [angles[name] for name in picked], size
        )
    except pose_draw.PoseDrawError as error:
        raise ActionRefused("setting_invalid") from error


class PoseSetMaker:
    """``CompiledAction.apply``: draws the choice through the one shared entry point."""

    def __init__(
        self,
        choice: pose_draw.PoseSelection,
        maker: Callable[..., Any] = pose_set_service.make_pose_set,
    ) -> None:
        self._choice = choice
        self._maker = maker

    def __call__(self, receipt_id: str) -> Mapping[str, Any]:
        try:
            made = self._maker(self._choice.bodies, self._choice.angles, self._choice.size)
        except OpenPoseInputError as error:
            raise ActionRefused("choice_unavailable", result={"code": "no_library"}) from error
        except (OSError, ValueError) as error:
            raise ActionRefused("compile_failed") from error
        return {
            "written": len(made.written),
            "present": len(made.present),
            "rewritten": len(made.rewritten),
            "total": len(made.identities),
        }


def _in_library(lister: Callable[[], tuple[str, ...]]) -> list[str]:
    stems = []
    for identity in lister():
        found = _STEM.fullmatch(identity)
        if found:
            stems.append(found.group(1))
    return stems[:MAX_IN_LIBRARY]


def pose_section(
    lister: Callable[[], tuple[str, ...]] = pose_set_service.pose_set_in_library,
) -> Section:
    stems = _in_library(lister)
    return Section(
        SECTION,
        {
            "bodies": [{"id": key, "label": label} for key, label in pose_draw.BODIES.items()],
            "angles": [
                {"id": pose_draw.angle_id(yaw, pitch), "label": pose_draw.angle_words(yaw, pitch)}
                for yaw, pitch in pose_draw.ANGLES
            ],
            "size": list(pose_draw.DEFAULT_SIZE),
            "min_side": pose_draw.MIN_SIDE,
            "max_side": pose_draw.MAX_SIDE,
            "in_library": stems,
        },
        truncated=len(stems) >= MAX_IN_LIBRARY,
    )


class PoseSetHandler(ControlHandler):
    def __init__(self, lister: Callable[[], tuple[str, ...]] | None = None) -> None:
        self._lister = lister

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if request.settings or request.recipe is not None:
            raise ActionRefused("setting_unknown")
        choice = choice_of(request.params)
        count = len(choice.items())
        width, height = choice.size
        return CompiledAction(
            (),
            (
                f"Draws {count} OpenPose picture{'' if count == 1 else 's'} "
                f"({len(choice.bodies)} body pose{'' if len(choice.bodies) == 1 else 's'} x "
                f"{len(choice.angles)} head angle{'' if len(choice.angles) == 1 else 's'}, {width}x{height}).",
                "They go into the OpenPose library on the PC, ready for a ControlNet unit to choose.",
                "Pictures already there are left as they are. Nothing is queued and no model is used.",
            ),
            (),
            (
                "pose_set",
                *choice.bodies,
                *(pose_draw.angle_id(*a) for a in choice.angles),
                f"{width}x{height}",
            ),
            reprocess=False,
            kind="followup",
            title="Make pose set",
            apply=PoseSetMaker(choice),
        )

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        lister = self._lister or pose_set_service.pose_set_in_library
        return (
            SectionSource(
                lambda: (pose_section(lister),),
                build_every=BUILD_SECONDS,
                feature=POSE_SET_FEATURE,
            ),
        )


HANDLER = PoseSetHandler()

__all__ = [
    "HANDLER",
    "POSE_SET_FEATURE",
    "PoseSetHandler",
    "PoseSetMaker",
    "angle_ids",
    "choice_of",
    "pose_section",
]
