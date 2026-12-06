"""Warning-only checks of reference-map files and their fit to a job's target size (CN-UX).

Nothing here blocks, edits or rewrites a map: each check returns an ``Advisory`` the picker, Preview and the Queue summary
show so a silent geometry or data problem is visible before a run. They cover:

* ``name_size_mismatch``: the ``WxH`` in a file name is not the image's real size;
* ``duplicate``: another library file has byte-identical content;
* ``aspect_mismatch``: the canvas shape differs from the target's by more than ``ASPECT_TOLERANCE`` (the figure shrinks,
  is cropped or is stretched, depending on the resize mode);
* ``not_pose_like``: a cheap colour heuristic says the image is not a coloured skeleton on a dark background.

The geometry helpers are pure. ``read_file_facts`` and ``survey_library`` read bounded library files and belong on a worker
thread, never on Tk.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: A canvas whose width/height ratio is within this fraction of the target's is treated as the same shape.
ASPECT_TOLERANCE = 0.10
#: Files above this size are listed without the pixel heuristic (header facts are still read).
MAX_HEURISTIC_BYTES = 8 * 1024 * 1024
#: At most this many library files are examined in one survey.
MAX_SURVEY_FILES = 2000

CODE_NAME_SIZE = "name_size_mismatch"
CODE_DUPLICATE = "duplicate"
CODE_ASPECT = "aspect_mismatch"
CODE_NOT_POSE = "not_pose_like"

RESIZE_FILL = "Resize and Fill"
RESIZE_CROP = "Crop and Resize"
RESIZE_JUST = "Just Resize"

_NAME_SIZE = re.compile(r"(?<!\d)(\d{2,5})x(\d{2,5})(?!\d)", re.IGNORECASE)
_DARK_MAX = 40  # a pixel whose brightest channel is below this is background
_LIT_MIN = 100  # a pixel whose brightest channel is at least this is clearly drawn
_SATURATED_SPREAD = 80  # max channel minus min channel for a "coloured" drawn pixel
_MIN_BACKGROUND = 0.80
_MIN_DRAWN = 0.001
_MIN_COLOURED = 0.5


@dataclass(frozen=True, slots=True)
class Advisory:
    code: str
    text: str


@dataclass(frozen=True, slots=True)
class PoseFileFacts:
    width: int
    height: int
    #: ``True``/``False`` from the colour heuristic; ``None`` when it was not run.
    pose_like: bool | None = None


@dataclass(frozen=True, slots=True)
class GeometryAssessment:
    """How one pose canvas lands in the target. ``fraction`` is the share of the target ``axis`` the figure keeps."""

    resize_mode: str
    axis: str
    fraction: float
    text: str
    fix: str = ""


def name_size_hint(identity: str) -> tuple[int, int] | None:
    """The last ``WxH`` in the file's stem, or ``None``."""

    stem = str(identity).replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    found = _NAME_SIZE.findall(stem)
    if not found:
        return None
    width, height = found[-1]
    return int(width), int(height)


def aspect_mismatch(canvas: tuple[int, int], target: tuple[int, int]) -> bool:
    cw, ch = canvas
    tw, th = target
    if min(cw, ch, tw, th) <= 0:
        return False
    return abs((cw / ch) / (tw / th) - 1.0) > ASPECT_TOLERANCE


def assess_geometry(
    canvas: tuple[int, int], target: tuple[int, int], resize_mode: str = RESIZE_FILL
) -> GeometryAssessment | None:
    """What the resize mode does to a canvas of another shape, or ``None`` when the shapes match closely enough."""

    if not aspect_mismatch(canvas, target):
        return None
    (cw, ch), (tw, th) = canvas, target
    fix = f"Use a pose canvas shaped like the target ({tw}x{th})."
    if resize_mode == RESIZE_CROP:
        scale = max(tw / cw, th / ch)
        kept_w, kept_h = tw / (cw * scale), th / (ch * scale)
        axis, fraction = ("width", kept_w) if kept_w < kept_h else ("height", kept_h)
        text = (
            f"Crop and Resize fills {tw}x{th} from the {cw}x{ch} pose canvas, so only about {fraction:.0%} of its "
            f"{axis} stays in frame and limbs can be cut off."
        )
        return GeometryAssessment(resize_mode, axis, fraction, text, fix)
    if resize_mode == RESIZE_JUST:
        stretch = (tw / cw) / (th / ch)
        wider = stretch if stretch >= 1 else 1 / stretch
        axis = "width" if stretch > 1 else "height"
        text = (
            f"Just Resize stretches the {cw}x{ch} pose canvas to {tw}x{th}: the figure is about {wider:.1f}x "
            f"{'wider' if stretch > 1 else 'taller'} than drawn and its proportions change."
        )
        return GeometryAssessment(resize_mode, axis, 1.0 / wider, text, fix)
    scale = min(tw / cw, th / ch)
    fill_w, fill_h = cw * scale / tw, ch * scale / th
    axis, fraction = ("width", fill_w) if fill_w < fill_h else ("height", fill_h)
    text = (
        f"Resize and Fill fits the whole {cw}x{ch} pose canvas inside {tw}x{th}, so it fills only about "
        f"{fraction:.0%} of the image {axis}: the figure will be much smaller than drawn."
    )
    return GeometryAssessment(RESIZE_FILL, axis, fraction, text, fix)


def looks_like_openpose(rgb: Any) -> bool:
    """Cheap heuristic over an ``(h, w, 3)`` ``uint8`` array: mostly dark, with some strongly coloured drawn pixels.

    An OpenPose map is a coloured skeleton on black. A photograph, a normal map (purple/blue), a depth map (grey) and a
    Canny map (white lines) fail it. It is a hint for a warning, never a verdict.
    """

    import numpy as np

    array = np.asarray(rgb)
    if array.ndim != 3 or array.shape[2] < 3 or array.size == 0:
        return False
    array = array[..., :3].astype(np.int16)
    brightest = array.max(axis=2)
    darkest = array.min(axis=2)
    total = brightest.size
    background = float((brightest < _DARK_MAX).sum()) / total
    lit = brightest >= _LIT_MIN
    drawn = float(lit.sum()) / total
    if background < _MIN_BACKGROUND or drawn < _MIN_DRAWN:
        return False
    coloured = float(((brightest - darkest >= _SATURATED_SPREAD) & lit).sum()) / float(lit.sum())
    return coloured >= _MIN_COLOURED


def _facts_from_image(image: Any, *, run_heuristic: bool) -> PoseFileFacts:
    width, height = image.size
    pose_like: bool | None = None
    if run_heuristic:
        image.load()
        work = image.convert("RGB")
        factor = max(1, -(-max(width, height) // 1024))
        if factor > 1:
            work = work.reduce(factor)  # box average keeps thin coloured lines visible
        pose_like = looks_like_openpose(work)
    return PoseFileFacts(int(width), int(height), pose_like)


def read_file_facts(path: Path, *, run_heuristic: bool = True) -> PoseFileFacts | None:
    """Size (header only) and the pose-colour hint of one library file; ``None`` when it cannot be read as an image."""

    from PIL import Image

    try:
        size = path.stat().st_size
        with Image.open(path) as image:
            return _facts_from_image(
                image, run_heuristic=run_heuristic and size <= MAX_HEURISTIC_BYTES
            )
    except (OSError, ValueError, SyntaxError, MemoryError, Image.DecompressionBombError):
        return None


def survey_library(
    root: Path | str | None,
    identities: Iterable[str],
    *,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, PoseFileFacts]:
    """Facts for each identity that resolves inside ``root`` (the library folder, see ``library_root``); others are left out."""

    from src.conditioning.openpose_library import OpenPoseInputError, resolve_library_file

    found: dict[str, PoseFileFacts] = {}
    for count, identity in enumerate(identities):
        if count >= MAX_SURVEY_FILES or (cancelled is not None and cancelled()):
            break
        try:
            path = resolve_library_file(root, identity)
        except OpenPoseInputError:
            continue
        facts = read_file_facts(path)
        if facts is not None:
            found[identity] = facts
    return found


def duplicate_groups(entries: Iterable[Any]) -> dict[str, tuple[str, ...]]:
    """``identity -> the other identities with the same SHA-256`` for every file that has a byte-identical twin."""

    by_hash: dict[str, list[str]] = defaultdict(list)
    for entry in entries:
        digest = str(getattr(entry, "sha256", "") or "")
        if digest:
            by_hash[digest].append(str(entry.identity))
    return {
        identity: tuple(sorted(other for other in group if other != identity))
        for group in by_hash.values()
        if len(group) > 1
        for identity in group
    }


def library_advisories(
    entries: Iterable[Any],
    facts: Mapping[str, PoseFileFacts],
    *,
    target: tuple[int, int] | None = None,
    resize_mode: str = RESIZE_FILL,
    pose_expected: bool = True,
) -> dict[str, tuple[Advisory, ...]]:
    """Every advisory per library identity (only identities with at least one appear)."""

    entry_list = list(entries)
    twins = duplicate_groups(entry_list)
    result: dict[str, tuple[Advisory, ...]] = {}
    for entry in entry_list:
        identity = str(entry.identity)
        found: list[Advisory] = []
        known = facts.get(identity)
        if known is not None:
            hint = name_size_hint(identity)
            if hint is not None and hint != (known.width, known.height):
                found.append(
                    Advisory(
                        CODE_NAME_SIZE,
                        f"The name says {hint[0]}x{hint[1]} but the image is {known.width}x{known.height}.",
                    )
                )
        if identity in twins:
            shown = ", ".join(twins[identity][:3]) + (", ..." if len(twins[identity]) > 3 else "")
            found.append(Advisory(CODE_DUPLICATE, f"Byte-identical to {shown}."))
        if known is not None and target is not None:
            geometry = assess_geometry((known.width, known.height), target, resize_mode)
            if geometry is not None:
                found.append(Advisory(CODE_ASPECT, geometry.text + " " + geometry.fix))
        if known is not None and pose_expected and known.pose_like is False:
            found.append(
                Advisory(
                    CODE_NOT_POSE,
                    "This does not look like an OpenPose skeleton (expected coloured lines on a mostly black "
                    "background). Preprocessor None passes the pixels as they are.",
                )
            )
        if found:
            result[identity] = tuple(found)
    return result


__all__ = [
    "ASPECT_TOLERANCE",
    "Advisory",
    "CODE_ASPECT",
    "CODE_DUPLICATE",
    "CODE_NAME_SIZE",
    "CODE_NOT_POSE",
    "GeometryAssessment",
    "PoseFileFacts",
    "RESIZE_CROP",
    "RESIZE_FILL",
    "RESIZE_JUST",
    "aspect_mismatch",
    "assess_geometry",
    "duplicate_groups",
    "library_advisories",
    "looks_like_openpose",
    "name_size_hint",
    "read_file_facts",
    "survey_library",
]
