"""Make the pose set in the configured OpenPose library: the one entry the PC dialog and the phone request both call.

Blocking (file and image work, a registry scan): call from a worker, never from Tk. Because both callers go through
``make_pose_set``, the PC and the phone make the identical set for the same choice (pose_draw puts a choice in canonical order).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from src.conditioning import pose_draw
from src.conditioning.openpose_library import (
    CODE_NO_LIBRARY,
    OpenPoseInputError,
    PoseSetResult,
    add_pose_set,
    library_root,
    list_pose_set,
)


def make_pose_set(
    bodies: Iterable[str] | None = None,
    angles: Iterable[Sequence[int]] | None = None,
    size: Sequence[int] = pose_draw.DEFAULT_SIZE,
    *,
    registry_factory: Callable[[], Any] | None = None,
) -> PoseSetResult:
    """Draw the chosen bodies x angles into ``models/OpenPose/app_made`` and rescan so pickers see them.

    ``None`` bodies or angles means all of them. Raises ``pose_draw.PoseDrawError`` for a choice outside the set and
    ``OpenPoseInputError`` when no WebUI root is configured.
    """

    choice = pose_draw.selection(bodies, angles, size)
    registry = registry_factory() if registry_factory is not None else _default_registry()
    root = library_root(getattr(registry, "webui_root", None))
    if root is None:
        raise OpenPoseInputError(
            CODE_NO_LIBRARY, "Configure the Stable Diffusion WebUI root first."
        )
    result = add_pose_set(root, choice)
    from src.conditioning.openpose_catalog import refresh_listing

    refresh_listing(registry)
    return result


def pose_set_in_library(*, registry_factory: Callable[[], Any] | None = None) -> tuple[str, ...]:
    """The app-made pictures now in the library (identities)."""

    registry = registry_factory() if registry_factory is not None else _default_registry()
    return list_pose_set(library_root(getattr(registry, "webui_root", None)))


def _default_registry() -> Any:
    from src.assets import AssetRegistry

    return AssetRegistry()


__all__ = ["make_pose_set", "pose_set_in_library"]
