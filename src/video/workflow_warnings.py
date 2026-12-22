"""The N1 warnings for a Comfy video workflow: experimental, licence and a cropped source (``policy_warnings.py``).

Experimental means *not production-promoted*, not *refused*: the Queue summary shows this warning and selecting
Queue records the job's own opt-in (``AGENTS.md`` section 2, ``VIDEO_PIPELINE.md`` section 10 invariant 4).  A
catalog entry may also declare ``backend_defaults["licence_warning"]`` (``title``, ``why``, ``fix``) when its model's
licence restricts what may be generated; it is shown and recorded the same way and never blocks.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from PIL import Image

from src.pipeline.policy_warnings import (
    CODE_VIDEO_END_FRAME_CROPPED,
    CODE_VIDEO_EXPERIMENTAL,
    CODE_VIDEO_LICENCE_RESTRICTION,
    CODE_VIDEO_NOT_QUALIFIED,
    CODE_VIDEO_SMOOTHING_UNAVAILABLE,
    CODE_VIDEO_SOURCE_CROPPED,
    PolicyWarning,
)
from src.video.licence_attestation import declared_attestation
from src.video.workflow_catalog_ltx25_flf import LTX25_ATTESTED_IDS, LTX25_FLF_ID
from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_CROP_WARNED_IDS,
    WAN_A14B_MAX_CROP_FRACTION,
)
from src.video.workflow_frame_count import (
    frame_count_advisory,
    frame_count_policy,
    length_not_run,
)
from src.video.workflow_readiness import WorkflowResourceReadiness, not_qualified_warning
from src.video.workflow_source_preparation import discarded_fraction, resolve_declared_target

#: LIM-VIDEO: the chosen frame size has not been run on this experimental workflow yet (warn with the figure, then run).
CODE_VIDEO_SIZE_NOT_RUN = "video_size_not_run"
#: LIMITS-VIDEO: the clip is longer than any that has been run on this workflow (warn, then run).
CODE_VIDEO_LENGTH_NOT_RUN = "video_length_not_run"
LTX25_LICENCE_FIX = (
    "LTX-2.5 is for non-explicit clips only: StableNew refuses a job whose prompt, LoRA or recipe name has an "
    "explicit word. It does not look at pictures; choose another engine for anything explicit."
)
#: What the approved full-picture A14B workflow measured at its sizes (VID-FRAME, 81 frames), quoted in the warning.
_FULL_PICTURE_PEAK_VRAM = "10.2 GB of the 12 GB card"
DEFAULT_WHY = "It has not been promoted for production use, so its output can vary and it has no qualification record."
# The workflows whose centred crop is warned about above ``WAN_A14B_MAX_CROP_FRACTION``.
_CROP_WARNED_IDS = WAN_A14B_CROP_WARNED_IDS | frozenset(LTX25_ATTESTED_IDS)
# The workflows that take an end image (V1 end frame): the A14B one, and LTX-2.5's start and end image.
_END_FRAME_WARNED_IDS = WAN_A14B_CROP_WARNED_IDS | {LTX25_FLF_ID}


def workflow_subject(spec: Any) -> str:
    return f"{spec.workflow_id}@{spec.workflow_version}"


def experimental_workflow_warning(spec: Any, *, alternative: str = "") -> PolicyWarning | None:
    """The warning for ``spec`` when it is experimental, else ``None``.

    ``alternative`` names an approved workflow to suggest (display name), when the caller knows one.
    """

    if spec is None or not getattr(spec, "is_experimental", False):
        return None
    notes = str(getattr(spec, "governance_notes", "") or "").strip()
    why = f"{DEFAULT_WHY} {notes}".strip()
    fix = "Queue runs it anyway and records your opt-in on the job."
    if alternative:
        fix += f" For a production result choose {alternative}."
    return PolicyWarning(
        code=CODE_VIDEO_EXPERIMENTAL,
        subject=workflow_subject(spec),
        title=f"{spec.display_name} is experimental.",
        why=why,
        fix=fix,
        source_gate="workflow_registry.governance",
    )


def licence_workflow_warning(spec: Any) -> PolicyWarning | None:
    """The warning ``spec``'s catalog entry declares about its model's licence, else ``None``."""

    declared = (getattr(spec, "backend_defaults", None) or {}).get("licence_warning")
    if not isinstance(declared, Mapping):
        return None
    return PolicyWarning(
        code=CODE_VIDEO_LICENCE_RESTRICTION,
        subject=workflow_subject(spec),
        title=str(declared.get("title") or ""),
        why=str(declared.get("why") or ""),
        fix=(
            # The published spec's text predates the admission check, so it is corrected here.
            LTX25_LICENCE_FIX
            if declared_attestation(spec.workflow_id) is not None
            else str(declared.get("fix") or "")
        ),
        source_gate="workflow_catalog.licence",
    )


def not_qualified_workflow_warning(spec: Any) -> PolicyWarning | None:
    """LIMITS-VIDEO: the warning when ``spec``'s resource policy says ``not_qualified``, else ``None``."""

    text = not_qualified_warning(WorkflowResourceReadiness.policy_for(spec))
    if not text:
        return None
    return PolicyWarning(
        code=CODE_VIDEO_NOT_QUALIFIED,
        subject=workflow_subject(spec),
        title=f"{spec.display_name} {spec.workflow_version} is not qualified.",
        why=text,
        fix="Queue runs it anyway; a failure repeats this warning.",
        source_gate="workflow_readiness.qualification_status",
    )


def accepted_workflow_warnings(spec: Any, *, opted_in: bool) -> tuple[PolicyWarning, ...]:
    """What a queued job records as accepted: licence, not qualified, and the experimental one it opted into."""

    if spec is None:
        return ()
    # A licence accepted once for every job (LTX-2.5) is not put to the operator again at Queue.
    accepted_once = declared_attestation(getattr(spec, "workflow_id", "")) is not None
    warnings = (
        experimental_workflow_warning(spec) if opted_in else None,
        None if accepted_once else licence_workflow_warning(spec),
        not_qualified_workflow_warning(spec),
    )
    return tuple(warning for warning in warnings if warning is not None)


def workflow_warning_records(spec: Any) -> list[dict[str, str]]:
    """What an engine's details say about ``spec``, as plain data: the Queue warnings and the licence fact."""

    if spec is None:
        return []
    warnings = (
        experimental_workflow_warning(spec),
        licence_workflow_warning(spec),
        not_qualified_workflow_warning(spec),
    )
    return [warning.as_dict() for warning in warnings if warning is not None]


def _crop_warning(policy: Any, subject: str, width: int, height: int) -> PolicyWarning | None:
    """VID-FRAME: the warning when ``policy``'s size for a ``width`` x ``height`` source crops more than it allows."""

    workflow_id = subject.partition("@")[0]
    if not isinstance(policy, Mapping) or not policy or workflow_id not in _CROP_WARNED_IDS:
        return None
    if width <= 0 or height <= 0:
        return None
    target = resolve_declared_target(policy, width, height)[1]
    cut = discarded_fraction((width, height), (target["width"], target["height"]))
    if cut <= WAN_A14B_MAX_CROP_FRACTION:
        return None
    sizes = policy.get("aspect_targets") or (policy["portrait_target"], policy["landscape_target"])
    offered = ", ".join(f"{size['width']}x{size['height']}" for size in sizes)
    return PolicyWarning(
        code=CODE_VIDEO_SOURCE_CROPPED,
        subject=subject,
        title=f"{cut:.0%} of the source picture is cut away.",
        why=(
            f"The source is {width}x{height} and the closest size this workflow offers, "
            f"{target['width']}x{target['height']}, has a different shape."
        ),
        fix=(
            "Queue runs it with the crop. To keep the whole picture, first crop or pad the source "
            f"to the shape of one of: {offered}."
        ),
        source_gate="workflow_source_preparation",
    )


def _size_not_run_warning(
    policy: Any, subject: str, width: int, height: int
) -> PolicyWarning | None:
    """LIM-VIDEO: the warning when ``policy`` declares ``run_sizes`` and the size it picks for a source is not among them.

    Warn, don't block: the job runs at the size the policy chose; the warning names the figure (pixels against the
    largest size run here) so a result is read with it.  A policy without ``run_sizes`` never warns."""

    if not isinstance(policy, Mapping) or width <= 0 or height <= 0:
        return None
    declared = policy.get("run_sizes")
    if not declared:
        return None
    run = [(int(item["width"]), int(item["height"])) for item in declared]
    target = resolve_declared_target(policy, width, height)[1]
    chosen = (int(target["width"]), int(target["height"]))
    if chosen in run:
        return None
    largest = max(run_width * run_height for run_width, run_height in run)
    pixels = chosen[0] * chosen[1]
    run_text = ", ".join(f"{run_width}x{run_height}" for run_width, run_height in run)
    if policy.get("run_sizes_were_the_limit"):
        why = (
            f"This workflow offered {run_text} only until now. {chosen[0]}x{chosen[1]} is {pixels:,} pixels, "
            f"{pixels / largest:.0%} of the largest of those; its memory and result here are unmeasured."
        )
    else:
        why = (
            f"Clips from this workflow have been run at {run_text} only (largest {largest:,} pixels). "
            f"{chosen[0]}x{chosen[1]} is {pixels:,} pixels, {pixels / largest:.0%} of that. The approved "
            f"full-picture workflow ran this size on the same weights at 81 frames with a peak of "
            f"{_FULL_PICTURE_PEAK_VRAM}; this workflow's own memory and result at it are unmeasured."
        )
    return PolicyWarning(
        code=CODE_VIDEO_SIZE_NOT_RUN,
        subject=subject,
        title=f"{chosen[0]}x{chosen[1]} has not been run on this workflow yet.",
        why=why,
        fix="Queue runs it anyway and records this warning on the job.",
        source_gate="workflow_catalog.run_sizes",
    )


def source_size_warning(spec: Any, width: int, height: int) -> PolicyWarning | None:
    policy = (getattr(spec, "backend_defaults", None) or {}).get("source_preparation")
    return _size_not_run_warning(policy, workflow_subject(spec), width, height)


def source_size_warning_for_path(policy: Any, subject: str, path: str) -> PolicyWarning | None:
    """The same warning for a file, read from its header only; ``None`` when it cannot be read."""

    size = image_size(path) if path else None
    if size is None:
        return None
    return _size_not_run_warning(policy, subject, *size)


def length_not_run_warning(spec: Any, frame_count: int) -> PolicyWarning | None:
    """LIMITS-VIDEO: the warning for a clip longer than the workflow's ``run_up_to`` (None otherwise)."""

    policy = frame_count_policy(spec)
    run_up_to = length_not_run(policy, frame_count)
    if run_up_to is None:
        return None
    return PolicyWarning(
        code=CODE_VIDEO_LENGTH_NOT_RUN,
        subject=workflow_subject(spec),
        title=f"{frame_count} frames is longer than any clip run here ({run_up_to}).",
        why=frame_count_advisory(policy, frame_count),
        fix="Queue runs it anyway and records this warning on the job.",
        source_gate="workflow_catalog.frame_count_policy.run_up_to",
    )


def smoothing_unavailable_warning(subject: str, *, rife_found: bool) -> PolicyWarning:
    """Smoothing is on and cannot run; the job runs anyway and the clip is not smoothed (warn, don't block)."""

    return PolicyWarning(
        code=CODE_VIDEO_SMOOTHING_UNAVAILABLE,
        subject=subject,
        title="This clip will not be smoothed.",
        why="This workflow declares no frame rate."
        if rife_found
        else "RIFE was not found on this PC.",
        fix="" if rife_found else "Put a RIFE release in tools/rife or set STABLENEW_RIFE_EXE.",
    )


def source_crop_warning(spec: Any, width: int, height: int) -> PolicyWarning | None:
    policy = (getattr(spec, "backend_defaults", None) or {}).get("source_preparation")
    return _crop_warning(policy, workflow_subject(spec), width, height)


def end_frame_crop_warning(
    subject: str, end_width: int, end_height: int, target: Mapping[str, Any] | None
) -> PolicyWarning | None:
    """V1 end frame: the warning when cutting the end image to the start image's ``target`` size loses too much."""

    workflow_id = subject.partition("@")[0]
    if not target or workflow_id not in _END_FRAME_WARNED_IDS or min(end_width, end_height) <= 0:
        return None
    width, height = int(target["width"]), int(target["height"])
    cut = discarded_fraction((end_width, end_height), (width, height))
    if cut <= WAN_A14B_MAX_CROP_FRACTION:
        return None
    return PolicyWarning(
        code=CODE_VIDEO_END_FRAME_CROPPED,
        subject=subject,
        title=f"{cut:.0%} of the end picture is cut away.",
        why=(
            f"The end image is {end_width}x{end_height}; it is cut to the clip's {width}x{height}, which the start "
            "image set and which has a different shape."
        ),
        fix="Queue runs it with the crop. To keep the whole end picture, give it the same shape as the start image.",
        source_gate="workflow_source_preparation",
    )


def _png_may_turn_after_its_pixels(path: str) -> bool:
    """Whether a PNG holds something behind its pixel data that could say how it is turned, or does not end properly.
    Only the chunk headers are read."""

    with open(path, "rb") as stream:
        stream.seek(8)  # the signature, which ``Image.open`` has checked
        pixels = False
        while len(head := stream.read(8)) == 8:
            length, kind = struct.unpack(">I4s", head)
            start = stream.tell()
            if kind == b"IEND":
                return False
            if kind == b"IDAT":
                pixels = True
            elif pixels and kind == b"eXIf":
                return True
            elif pixels and kind in (b"tEXt", b"zTXt", b"iTXt"):
                keyword = stream.read(min(length, 80)).partition(b"\0")[0]
                if keyword in (b"XML:com.adobe.xmp", b"Raw profile type exif"):
                    return True
            stream.seek(start + length + 4)  # past the data and its checksum
    return True


def _orientation(image: Image.Image, path: str) -> int:
    """The EXIF orientation of an opened image.

    Pillow's PNG ``getexif`` decodes every pixel, to look behind them, unless an ``eXIf`` chunk came first; a large
    source then stalls the Tk thread for seconds. The header alone answers when nothing relevant follows the pixels.
    """

    if (
        image.format == "PNG"
        and "exif" not in image.info
        and not _png_may_turn_after_its_pixels(path)
    ):
        exif = Image.Image.getexif(image)
    else:
        exif = image.getexif()
    return int(exif.get(0x0112, 1) or 1)


def image_size(path: str) -> tuple[int, int] | None:
    """A source image's displayed size from its header, or ``None`` when it cannot be read."""

    if not path or not Path(path).is_file():
        return None
    try:
        with Image.open(path) as image:
            width, height = image.size
            if _orientation(image, path) >= 5:  # rotated a quarter turn on load
                width, height = height, width
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    return width, height


def end_frame_crop_warning_for_paths(
    policy: Any, subject: str, source_path: str, end_path: str
) -> PolicyWarning | None:
    """The same warning for two files, read from their headers only."""

    source, end = image_size(source_path), image_size(end_path)
    if not isinstance(policy, Mapping) or not policy or source is None or end is None:
        return None
    return end_frame_crop_warning(
        subject, end[0], end[1], resolve_declared_target(policy, *source)[1]
    )


def source_crop_warning_for_path(policy: Any, subject: str, path: str) -> PolicyWarning | None:
    """The same warning for a file, read from its header only; ``None`` when it cannot be read."""

    size = image_size(path)
    if not isinstance(policy, Mapping) or size is None:
        return None
    return _crop_warning(policy, subject, *size)


__all__ = [
    "CODE_VIDEO_SIZE_NOT_RUN",
    "DEFAULT_WHY",
    "accepted_workflow_warnings",
    "end_frame_crop_warning",
    "smoothing_unavailable_warning",
    "end_frame_crop_warning_for_paths",
    "image_size",
    "experimental_workflow_warning",
    "licence_workflow_warning",
    "source_crop_warning",
    "source_crop_warning_for_path",
    "source_size_warning",
    "source_size_warning_for_path",
    "workflow_subject",
    "workflow_warning_records",
]
