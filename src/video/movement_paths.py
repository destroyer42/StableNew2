"""Movement paths drawn on a picture, compiled to Wan-Move point tracks.

``MovementPaths`` v1 is the small document a drawing screen saves; it knows
nothing about ComfyUI::

    {"version": 1,
     "frame": {"width": 832, "height": 480,
               "crop": {"x": 0, "y": 0, "width": 1, "height": 1}},
     "paths": [{"kind": "move",                      # or "hold"
                "spot": {"x": 0.3, "y": 0.5, "radius": 0.12},
                "line": [{"x": 0.3, "y": 0.5}, {"x": 0.7, "y": 0.5}],  # move only
                "timing": "steady", "start": 0, "end": 1}]}

``frame`` is the output frame the paths were drawn on (after the centre crop) and
the part of the source picture it shows, as shares of the source. Spot and line
positions are shares of the output frame; ``radius`` is a share of its short side.

``compile_movement_paths`` returns the ``track_coords`` JSON that
``WanMoveTracksFromCoords`` reads: one list per point, one ``{x, y}`` per output
frame, in output-frame pixels. It refuses with a reason and never clamps. A
position that is hidden (the path has ended, the point has left the frame, or
another point holds its cell) is ``x = -1, y = -1``; ``track_mask`` is not used.

The node reads frames 0, 4, 8, ... only, in 8x8 pixel cells, and shuffles point
order with an unseeded random call, so no two points may share a cell at a read
frame or the same job would not repeat.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = 1
MAX_PATHS = 6
MIN_LINE_POINTS = 2
MAX_LINE_POINTS = 24
MAX_POINTS = 200
MIN_SPACING_PX = 8
CELL_PX = 8
SAMPLE_STRIDE = 4
DEFAULT_RADIUS = 0.12
MAX_RADIUS = 0.5
MIN_LINE_LENGTH_PX = 8.0

PATH_KINDS = ("move", "hold")
TIMINGS = ("steady", "ease_in", "ease_out", "ease_both")

_HIDDEN = (-1, -1)


class MovementPathsError(ValueError):
    """The document cannot be compiled; the message says why."""


@dataclass(frozen=True)
class MovementPath:
    kind: str
    spot_x: float
    spot_y: float
    radius: float
    line: tuple[tuple[float, float], ...]
    timing: str
    start: float
    end: float


@dataclass(frozen=True)
class MovementPaths:
    width: int
    height: int
    crop: tuple[float, float, float, float]
    paths: tuple[MovementPath, ...]


@dataclass(frozen=True)
class CompiledTracks:
    track_coords: str
    length: int
    point_count: int
    points_per_path: tuple[int, ...]
    spacing_px: int


def _object(
    value: Any, name: str, required: Sequence[str], optional: Sequence[str] = ()
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise MovementPathsError(f"{name} must be an object")
    unknown = sorted(str(key) for key in value if key not in (*required, *optional))
    if unknown:
        raise MovementPathsError(f"{name} has unknown keys: {', '.join(unknown)}")
    missing = [key for key in required if key not in value]
    if missing:
        raise MovementPathsError(f"{name} is missing: {', '.join(missing)}")
    return value


def _list(value: Any, name: str, low: int, high: int) -> Sequence[Any]:
    if not isinstance(value, (list, tuple)):
        raise MovementPathsError(f"{name} must be a list")
    if not low <= len(value) <= high:
        raise MovementPathsError(f"{name} needs {low} to {high} entries, got {len(value)}")
    return value


def _share(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MovementPathsError(f"{name} must be a number")
    if not 0 <= value <= 1:  # also false for NaN
        raise MovementPathsError(f"{name} must be from 0 to 1, got {value}")
    return float(value)


def _whole(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise MovementPathsError(f"{name} must be a positive whole number")
    return value


def _parse_path(raw: Any, name: str) -> MovementPath:
    data = _object(raw, name, ("kind", "spot"), ("line", "timing", "start", "end"))
    kind = data["kind"]
    if kind not in PATH_KINDS:
        raise MovementPathsError(f"{name}.kind must be one of {', '.join(PATH_KINDS)}")
    spot = _object(data["spot"], f"{name}.spot", ("x", "y"), ("radius",))
    radius = _share(spot.get("radius", DEFAULT_RADIUS), f"{name}.spot.radius")
    if not 0 < radius <= MAX_RADIUS:
        raise MovementPathsError(f"{name}.spot.radius must be above 0 and at most {MAX_RADIUS}")
    timing = data.get("timing", "steady")
    if timing not in TIMINGS:
        raise MovementPathsError(f"{name}.timing must be one of {', '.join(TIMINGS)}")
    start = _share(data.get("start", 0), f"{name}.start")
    end = _share(data.get("end", 1), f"{name}.end")
    if not start < end:
        raise MovementPathsError(f"{name}.start must be before its end")

    line: tuple[tuple[float, float], ...] = ()
    if kind == "hold":
        if "line" in data:
            raise MovementPathsError(f"{name} is a hold and cannot have a line")
        if start != 0 or timing != "steady":
            raise MovementPathsError(f"{name} is a hold: start must be 0 and timing steady")
    else:
        if "line" not in data:
            raise MovementPathsError(f"{name} is a move and needs a line")
        points = _list(data["line"], f"{name}.line", MIN_LINE_POINTS, MAX_LINE_POINTS)
        parsed = []
        for index, point in enumerate(points):
            label = f"{name}.line[{index}]"
            xy = _object(point, label, ("x", "y"))
            parsed.append((_share(xy["x"], f"{label}.x"), _share(xy["y"], f"{label}.y")))
        line = tuple(parsed)
    return MovementPath(
        kind=kind,
        spot_x=_share(spot["x"], f"{name}.spot.x"),
        spot_y=_share(spot["y"], f"{name}.spot.y"),
        radius=radius,
        line=line,
        timing=timing,
        start=start,
        end=end,
    )


def parse_movement_paths(raw: Any) -> MovementPaths:
    """Check a ``MovementPaths`` v1 document and return it typed."""

    data = _object(raw, "document", ("version", "frame", "paths"))
    version = data["version"]
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise MovementPathsError(f"document.version must be {SCHEMA_VERSION}")
    frame = _object(data["frame"], "frame", ("width", "height", "crop"))
    crop = _object(frame["crop"], "frame.crop", ("x", "y", "width", "height"))
    x, y, width, height = (
        _share(crop[key], f"frame.crop.{key}") for key in ("x", "y", "width", "height")
    )
    if width <= 0 or height <= 0 or x + width > 1 + 1e-9 or y + height > 1 + 1e-9:
        raise MovementPathsError("frame.crop must be a non-empty area inside the source picture")
    paths = _list(data["paths"], "paths", 1, MAX_PATHS)
    return MovementPaths(
        width=_whole(frame["width"], "frame.width"),
        height=_whole(frame["height"], "frame.height"),
        crop=(x, y, width, height),
        paths=tuple(_parse_path(path, f"paths[{index}]") for index, path in enumerate(paths)),
    )


def _round(value: float) -> int:
    return math.floor(value + 0.5)


def _smooth(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Two corner-cutting passes; the ends stay and nothing leaves the hull."""

    for _ in range(2):
        cut = [points[0]]
        for (ax, ay), (bx, by) in zip(points, points[1:], strict=False):
            cut.append((0.75 * ax + 0.25 * bx, 0.75 * ay + 0.25 * by))
            cut.append((0.25 * ax + 0.75 * bx, 0.25 * ay + 0.75 * by))
        cut.append(points[-1])
        points = cut
    return points


def _point_at(
    points: Sequence[tuple[float, float]], lengths: Sequence[float], share: float
) -> tuple[float, float]:
    """The position ``share`` of the way along the line, measured by distance."""

    target = share * lengths[-1]
    for index in range(1, len(points)):
        if lengths[index] >= target and lengths[index] > lengths[index - 1]:
            part = (target - lengths[index - 1]) / (lengths[index] - lengths[index - 1])
            (ax, ay), (bx, by) = points[index - 1], points[index]
            return ax + (bx - ax) * part, ay + (by - ay) * part
    return points[-1]


def _ease(timing: str, progress: float) -> float:
    if timing == "ease_in":
        return progress * progress
    if timing == "ease_out":
        return 1 - (1 - progress) ** 2
    if timing == "ease_both":
        return progress * progress * (3 - 2 * progress)
    return progress


def _offsets(
    path: MovementPath, name: str, width: int, height: int, length: int
) -> list[tuple[int, int] | None]:
    """How far the path's points have shifted at each frame; None once it has ended."""

    points: list[tuple[float, float]] = []
    lengths = [0.0]
    if path.kind == "move":
        raw = [(x * width, y * height) for x, y in path.line]
        if math.dist(raw[0], (path.spot_x * width, path.spot_y * height)) > MIN_SPACING_PX:
            raise MovementPathsError(f"{name}.line must start at the spot's centre")
        points = _smooth(raw)
        for before, after in zip(points, points[1:], strict=False):
            lengths.append(lengths[-1] + math.dist(before, after))
        if lengths[-1] < MIN_LINE_LENGTH_PX:
            raise MovementPathsError(f"{name}.line is too short to move; use a hold")
        if (path.end - path.start) * (length - 1) < SAMPLE_STRIDE:
            raise MovementPathsError(
                f"{name} moves for less than {SAMPLE_STRIDE} frames, which the model cannot see"
            )

    offsets: list[tuple[int, int] | None] = []
    for frame in range(length):
        at = frame / (length - 1)
        if at > path.end:
            offsets.append(None)
        elif not points or at <= path.start:
            offsets.append((0, 0))
        else:
            progress = _ease(path.timing, (at - path.start) / (path.end - path.start))
            x, y = _point_at(points, lengths, progress)
            # Whole-pixel shift, the same for every point of the path.
            offsets.append((_round(x) - _round(points[0][0]), _round(y) - _round(points[0][1])))
    return offsets


def _disc(
    path: MovementPath, name: str, width: int, height: int, spacing: int, single_point: bool
) -> list[tuple[int, int]]:
    """Grid points of the grabbed circle that are inside the frame, centre first."""

    cx, cy = _round(path.spot_x * width), _round(path.spot_y * height)
    if not (cx < width and cy < height):
        raise MovementPathsError(f"{name}.spot centre is outside the frame")
    if single_point:
        return [(cx, cy)]
    radius = path.radius * min(width, height)
    steps = int(radius // spacing)
    offsets = [
        (i * spacing, j * spacing)
        for j in range(-steps, steps + 1)
        for i in range(-steps, steps + 1)
        if (i * spacing) ** 2 + (j * spacing) ** 2 <= radius**2
    ]
    offsets.sort(key=lambda d: (d[0] ** 2 + d[1] ** 2, d[1], d[0]))
    return [
        (cx + dx, cy + dy) for dx, dy in offsets if 0 <= cx + dx < width and 0 <= cy + dy < height
    ]


def _keep_apart(groups: Sequence[tuple[int, list[tuple[int, int]]]]) -> list[tuple[int, int, int]]:
    """Drop, in priority order, every start closer than the spacing to a kept one."""

    cells: dict[tuple[int, int], list[tuple[int, int]]] = {}
    kept: list[tuple[int, int, int]] = []
    for index, points in groups:
        for x, y in points:
            column, row = x // MIN_SPACING_PX, y // MIN_SPACING_PX
            if any(
                max(abs(x - other_x), abs(y - other_y)) < MIN_SPACING_PX
                for i in (column - 1, column, column + 1)
                for j in (row - 1, row, row + 1)
                for other_x, other_y in cells.get((i, j), ())
            ):
                continue
            cells.setdefault((column, row), []).append((x, y))
            kept.append((index, x, y))
    return kept


def compile_movement_paths(
    document: Any,
    *,
    width: int,
    height: int,
    length: int,
    single_point: bool = False,
) -> CompiledTracks:
    """Compile a document for one clip size and frame count.

    Moving paths come first, then holds, each in document order, and a path's
    points centre first; that order decides which of two close points stays.
    ``single_point`` keeps only each spot's centre.
    """

    parsed = document if isinstance(document, MovementPaths) else parse_movement_paths(document)
    width, height = _whole(width, "width"), _whole(height, "height")
    length = _whole(length, "length")
    if width % 16 or height % 16:
        raise MovementPathsError("width and height must be multiples of 16")
    if length < 5 or length % SAMPLE_STRIDE != 1:
        raise MovementPathsError("length must be 4n+1 and at least 5")
    if (parsed.width, parsed.height) != (width, height):
        raise MovementPathsError(
            f"the paths were drawn on a {parsed.width}x{parsed.height} frame, not {width}x{height}"
        )

    names = [f"paths[{index}]" for index in range(len(parsed.paths))]
    offsets = [
        _offsets(path, name, width, height, length)
        for path, name in zip(parsed.paths, names, strict=True)
    ]
    order = sorted(range(len(parsed.paths)), key=lambda i: (parsed.paths[i].kind == "hold", i))

    spacing = MIN_SPACING_PX
    while True:
        kept = _keep_apart(
            [
                (i, _disc(parsed.paths[i], names[i], width, height, spacing, single_point))
                for i in order
            ]
        )
        if len(kept) <= MAX_POINTS:
            break
        spacing += 1

    counts = [0] * len(parsed.paths)
    for index, _, _ in kept:
        counts[index] += 1
    for name, count in zip(names, counts, strict=True):
        if not count:
            raise MovementPathsError(f"{name} is covered by other paths; move it or remove it")

    tracks: list[list[tuple[int, int]]] = []
    for index, x, y in kept:
        track = []
        for offset in offsets[index]:
            if offset is None:
                track.append(_HIDDEN)
                continue
            px, py = x + offset[0], y + offset[1]
            track.append((px, py) if 0 <= px < width and 0 <= py < height else _HIDDEN)
        tracks.append(track)

    for frame in range(0, length, SAMPLE_STRIDE):
        used: set[tuple[int, int]] = set()
        for track in tracks:
            if track[frame] == _HIDDEN:
                continue
            cell = (track[frame][0] // CELL_PX, track[frame][1] // CELL_PX)
            if cell in used:
                track[frame] = _HIDDEN
            else:
                used.add(cell)

    track_coords = json.dumps(
        [[{"x": x, "y": y} for x, y in track] for track in tracks],
        separators=(",", ":"),
    )
    return CompiledTracks(
        track_coords=track_coords,
        length=length,
        point_count=len(tracks),
        points_per_path=tuple(counts),
        spacing_px=spacing,
    )
