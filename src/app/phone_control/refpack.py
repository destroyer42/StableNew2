"""REFPACK-PHONE: the phone halves of the face-reference unit (PR 1019) and the pose set (PR 1021).

Two things, sharing one gateway feature pair:

* ``pose_set`` control: the phone sends a choice of bodies and head angles; the PC calls ``pose_set_service.make_pose_set``
  (the same call as the PC's Make pose set dialog, so the same choice makes byte-identical files) from the confirm step,
  worker-side, and answers the library names. Idempotent by receipt: re-making a set rewrites nothing.
* ``refpack`` section: the library pictures by SHA-256 (name is the file name only), the pose set's choices, and the Face
  reference default (``identity_unit.DEFAULT_MODEL``, weight 0.8). ``run_pack``'s ``row_units`` names a picture by digest;
  ``row_units`` here turns it into a unit before the row's own units. Nothing is downloaded; a digest the library does not
  hold is ``choice_unavailable``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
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
from src.conditioning import identity_unit, pose_draw

log = logging.getLogger(__name__)

CONTROL = "pose_set"
POSE_FEATURE = "pose_set"
UNITS_FEATURE = "row_units"
MAX_PICTURES = 300
MAX_ROW_UNITS = 20
POSE_PREFIX = "app_made/"

#: Tests replace this with a registry that points at a temporary library.
RegistryFactory = Callable[[], Any]
_registry_factory: RegistryFactory | None = None


def set_registry_factory(factory: RegistryFactory | None) -> None:
    global _registry_factory
    _registry_factory = factory


def _registry() -> Any:
    if _registry_factory is not None:
        return _registry_factory()
    from src.assets import AssetRegistry

    return AssetRegistry()


def pictures() -> list[dict[str, str]]:
    """The library's pictures: ``{name, digest, kind}``; a pose picture is one the app made or any under the library."""

    from src.conditioning.openpose_catalog import cached_listing, refresh_listing

    registry = _registry()
    listing = cached_listing(registry)
    if not listing.entries:
        listing = refresh_listing(registry)
    found = []
    for entry in sorted(listing.entries, key=lambda item: item.identity)[:MAX_PICTURES]:
        found.append(
            {
                "name": entry.identity.rsplit("/", 1)[-1][:120],
                "digest": entry.sha256,
                "kind": "pose",
                "identity": entry.identity,
            }
        )
    return found


def _public(items: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    """Faces can be any picture the owner approves, so the phone is offered every picture for a face and the app-made
    pose set for a pose."""

    found = []
    for item in items:
        base = {"name": item["name"], "digest": item["digest"]}
        found.append(
            {**base, "kind": "pose" if item["identity"].startswith(POSE_PREFIX) else "face"}
        )
    return found


def section() -> Section:
    from src.conditioning.pose_set_service import pose_set_in_library

    items = pictures()
    try:
        made = list(pose_set_in_library(registry_factory=_registry))[:90]
    except Exception as error:  # noqa: BLE001 - no library configured: an empty list is the honest answer
        log.debug("No pose set listing (%s)", type(error).__name__)
        made = []
    return Section(
        "refpack",
        {
            "pictures": _public(items),
            "bodies": [{"id": key, "label": label} for key, label in pose_draw.BODIES.items()],
            "angles": [
                {"yaw": yaw, "pitch": pitch, "label": pose_draw.angle_words(yaw, pitch)[:60]}
                for yaw, pitch in pose_draw.ANGLES
            ],
            "face": {"model": identity_unit.DEFAULT_MODEL, "weight": identity_unit.DEFAULT_WEIGHT},
            "made": made,
        },
    )


def row_units(raw: Any, rows: Sequence[int]) -> dict[int, tuple[dict[str, Any], ...]]:
    """``{row: units}`` from ``[{row, kind, picture}]``: one face unit, then one pose unit, per row. ``picture`` is a
    library SHA-256; an unknown digest, a row outside the run or a repeated kind is refused."""

    if raw in (None, []):
        return {}
    if not isinstance(raw, list) or len(raw) > MAX_ROW_UNITS:
        raise ActionRefused("setting_invalid")
    by_digest = {item["digest"]: item for item in pictures()}
    found: dict[int, dict[str, dict[str, Any]]] = {}
    for item in raw:
        if not isinstance(item, Mapping) or set(item) != {"row", "kind", "picture"}:
            raise ActionRefused("setting_invalid")
        row, kind, digest = item["row"], item["kind"], item["picture"]
        if type(row) is not int or row not in rows or kind not in ("face", "pose"):
            raise ActionRefused("setting_invalid")
        picture = by_digest.get(digest) if isinstance(digest, str) else None
        if picture is None:
            raise ActionRefused("choice_unavailable")
        if kind in found.setdefault(row, {}):
            raise ActionRefused("setting_invalid")
        if kind == "face":
            unit = identity_unit.new_identity_unit(picture["identity"])
        else:
            from src.gui_v2.controlnet_guidance import new_unit

            unit = new_unit("openpose", asset=picture["identity"])
        found[row][kind] = unit
    return {
        row: tuple(units[kind] for kind in ("face", "pose") if kind in units)
        for row, units in found.items()
    }


def _choice(params: Mapping[str, Any]) -> tuple[list[str] | None, list[tuple[int, int]] | None]:
    bodies = params.get("bodies")
    angles = params.get("angles")
    if bodies is not None and (
        not isinstance(bodies, list) or not all(isinstance(b, str) for b in bodies)
    ):
        raise ActionRefused("setting_invalid")
    chosen: list[tuple[int, int]] | None = None
    if angles is not None:
        if not isinstance(angles, list) or not all(
            isinstance(a, list) and len(a) == 2 and all(type(v) is int for v in a) for a in angles
        ):
            raise ActionRefused("setting_invalid")
        chosen = [(a[0], a[1]) for a in angles]
    return bodies, chosen


class PoseSetHandler(ControlHandler):
    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        bodies, angles = _choice(request.params)
        try:
            choice = pose_draw.selection(bodies, angles)
        except pose_draw.PoseDrawError as error:
            raise ActionRefused("setting_invalid") from error
        count = len(tuple(choice.items()))

        def apply(receipt_id: str) -> Mapping[str, Any]:
            from src.conditioning.openpose_library import OpenPoseInputError
            from src.conditioning.pose_set_service import make_pose_set

            try:
                made = make_pose_set(bodies, angles, registry_factory=_registry)
            except OpenPoseInputError as error:
                raise ActionRefused("control_unavailable") from error
            return {
                "identities": list(made.identities)[:90],
                "written": len(made.written) + len(made.rewritten),
                "present": len(made.present),
            }

        return CompiledAction(
            (),
            (
                f"Draw {count} pose picture{'s' if count != 1 else ''} into the OpenPose library.",
                "Pictures already there are left alone. Nothing is downloaded or queued.",
            ),
            (),
            (CONTROL, *(str(part) for part in choice.items())),
            reprocess=False,
            kind="followup",
            title="Make pose set",
            queue_position="none",
            apply=apply,
        )

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        return (SectionSource(lambda: (section(),), build_every=60.0, feature=POSE_FEATURE),)


HANDLER = PoseSetHandler()

__all__ = ["CONTROL", "HANDLER", "pictures", "row_units", "section"]
