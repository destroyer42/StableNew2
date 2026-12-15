"""MovementPaths v1 and its compiled Wan-Move tracks."""

from __future__ import annotations

import copy
import json
import math

import pytest

from src.video.movement_paths import (
    MAX_POINTS,
    MovementPathsError,
    compile_movement_paths,
    parse_movement_paths,
)

WIDTH, HEIGHT, LENGTH = 832, 480, 81


def _move(x=0.3, y=0.5, to=(0.7, 0.5), radius=0.12, **extra):
    return {
        "kind": "move",
        "spot": {"x": x, "y": y, "radius": radius},
        "line": [{"x": x, "y": y}, {"x": to[0], "y": to[1]}],
        **extra,
    }


def _hold(x=0.8, y=0.2, radius=0.1, **extra):
    return {"kind": "hold", "spot": {"x": x, "y": y, "radius": radius}, **extra}


def _document(*paths, width=WIDTH, height=HEIGHT):
    return {
        "version": 1,
        "frame": {
            "width": width,
            "height": height,
            "crop": {"x": 0, "y": 0, "width": 1, "height": 1},
        },
        "paths": list(paths),
    }


def _compile(document, **overrides):
    size = {"width": WIDTH, "height": HEIGHT, "length": LENGTH, **overrides}
    return compile_movement_paths(document, **size)


def _tracks(compiled):
    return [[(p["x"], p["y"]) for p in track] for track in json.loads(compiled.track_coords)]


def _assert_track_rules(tracks, width=WIDTH, height=HEIGHT, length=LENGTH):
    assert 0 < len(tracks) <= MAX_POINTS
    for track in tracks:
        assert len(track) == length
        assert 0 <= track[0][0] < width and 0 <= track[0][1] < height
        for x, y in track:
            assert (x, y) == (-1, -1) or (0 <= x < width and 0 <= y < height)
    for frame in range(0, length, 4):
        cells = [(t[frame][0] // 8, t[frame][1] // 8) for t in tracks if t[frame] != (-1, -1)]
        assert len(cells) == len(set(cells)), f"shared cell at frame {frame}"


def test_same_document_gives_byte_identical_json() -> None:
    document = _document(_move(), _hold())
    first = _compile(document)
    second = _compile(copy.deepcopy(document))
    assert first.track_coords.encode() == second.track_coords.encode()
    assert first == second


@pytest.mark.parametrize("length", [5, 49, 81])
def test_tracks_follow_the_node_rules(length) -> None:
    document = _document(
        _move(radius=0.5),
        _move(x=0.7, y=0.5, to=(0.3, 0.5), radius=0.5),
        _move(x=0.02, y=0.02, to=(0.98, 0.98), radius=0.3, timing="ease_both"),
        _hold(x=0.5, y=0.5, radius=0.5),
        _move(x=0.99, y=0.5, to=(0.0, 0.5), radius=0.05, end=0.9) if length > 5 else _hold(),
    )
    compiled = _compile(document, length=length)
    tracks = _tracks(compiled)
    _assert_track_rules(tracks, length=length)
    assert compiled.point_count == len(tracks) == sum(compiled.points_per_path)
    starts = [track[0] for track in tracks]
    for index, (x, y) in enumerate(starts):
        for other_x, other_y in starts[index + 1 :]:
            assert math.hypot(x - other_x, y - other_y) >= 8


def test_spacing_grows_to_keep_at_most_200_points() -> None:
    small = _compile(_document(_move(radius=0.04)))
    large = _compile(_document(_move(radius=0.5)))
    assert small.spacing_px == 8
    assert large.spacing_px > 8
    assert large.point_count <= MAX_POINTS


def test_move_reaches_its_end_and_a_hold_stays_still() -> None:
    compiled = _compile(_document(_move(), _hold()), single_point=True)
    moving, held = _tracks(compiled)
    assert moving[0] == (250, 240)
    assert moving[-1] == (582, 240)
    assert held == [(666, 96)] * LENGTH


def test_line_is_resampled_by_distance_not_by_drawn_points() -> None:
    even = _move(to=(0.7, 0.5))
    bunched = copy.deepcopy(even)
    bunched["line"] = [{"x": x, "y": 0.5} for x in (0.3, 0.31, 0.32, 0.33, 0.34, 0.35, 0.7)]
    a = _tracks(_compile(_document(even), single_point=True))[0]
    b = _tracks(_compile(_document(bunched), single_point=True))[0]
    assert all(abs(p[0] - q[0]) <= 1 and p[1] == q[1] for p, q in zip(a, b, strict=True))


def test_timing_start_end_and_easing() -> None:
    def centre(**extra):
        return _tracks(_compile(_document(_move(**extra)), single_point=True))[0]

    late = centre(start=0.5)
    assert late[:41] == [(250, 240)] * 41 and late[41] != (250, 240)
    early = centre(end=0.5)
    assert early[40] == (582, 240)
    assert early[41:] == [(-1, -1)] * 40
    steady, ease_in, ease_out = (centre(timing=t) for t in ("steady", "ease_in", "ease_out"))
    assert ease_in[20][0] < steady[20][0] < ease_out[20][0]
    assert centre(timing="ease_both")[40] == steady[40]


def test_a_later_cell_clash_hides_the_lower_priority_point() -> None:
    crossing = _move(x=0.7, y=0.5, to=(0.3, 0.5))
    first, second = _tracks(_compile(_document(_move(), crossing), single_point=True))
    assert first[40] != (-1, -1)
    assert second[40] == (-1, -1)


def test_moving_paths_win_over_holds() -> None:
    compiled = _compile(_document(_hold(x=0.3, y=0.5, radius=0.1), _move(radius=0.05)))
    assert compiled.points_per_path[1] == _compile(_document(_move(radius=0.05))).point_count


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ({}, "missing"),
        (_document(), "paths needs 1 to 6"),
        (_document(*[_hold()] * 7), "paths needs 1 to 6"),
        ({**_document(_hold()), "version": 2}, "version"),
        ({**_document(_hold()), "extra": 1}, "unknown keys"),
        (_document(_move(to=(1.2, 0.5))), "from 0 to 1"),
        (_document(_move(to=(float("nan"), 0.5))), "from 0 to 1"),
        (_document(_move(x=True, to=(0.7, 0.5))), "must be a number"),
        (_document(_move(radius=0.6)), "radius"),
        (_document(_move(radius=0)), "radius"),
        (_document(_move(timing="bounce")), "timing"),
        (_document(_move(start=0.5, end=0.5)), "before its end"),
        (_document(_move(end=0.02)), "less than 4 frames"),
        (_document(_move(to=(0.3, 0.5))), "too short"),
        (_document(_hold(line=[{"x": 0.1, "y": 0.1}] * 2)), "cannot have a line"),
        (_document(_hold(start=0.2)), "start must be 0"),
        (_document(_hold(x=1.0)), "outside the frame"),
        (_document({"kind": "move", "spot": {"x": 0.5, "y": 0.5}}), "needs a line"),
        (_document({**_move(), "spot": {"x": 0.1, "y": 0.5}}), "spot's centre"),
        (_document(_hold(), _hold()), "covered by other paths"),
    ],
)
def test_refuses_with_a_reason(document, reason) -> None:
    with pytest.raises(MovementPathsError, match=reason):
        _compile(document)


@pytest.mark.parametrize(
    ("size", "reason"),
    [
        ({"width": 480, "height": 832}, "drawn on a 832x480 frame"),
        ({"width": 840}, "multiples of 16"),
        ({"length": 80}, "4n\\+1"),
        ({"length": 1}, "4n\\+1"),
        ({"length": 81.0}, "whole number"),
    ],
)
def test_refuses_a_size_that_does_not_fit(size, reason) -> None:
    with pytest.raises(MovementPathsError, match=reason):
        _compile(_document(_move()), **size)


def test_a_parsed_document_compiles_like_the_raw_one() -> None:
    document = _document(_move())
    assert _compile(parse_movement_paths(document)) == _compile(document)
