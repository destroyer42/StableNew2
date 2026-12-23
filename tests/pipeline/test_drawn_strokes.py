"""PHONE-PICTURE-TOOLS slice 2: strokes painted on the phone become a mask at the picture's own size."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from src.pipeline.drawn_strokes import MAX_POINTS, MAX_STROKES, checked_drawing, draw_mask


def _stroke(points, size=0.1, tool="brush"):
    return {"tool": tool, "size": size, "points": points}


def _drawing(*strokes):
    return {"v": 1, "strokes": list(strokes)}


def _pixels(drawing, size):
    with Image.open(io.BytesIO(draw_mask(drawing, size))) as mask:
        assert (mask.mode, mask.format, mask.size) == ("L", "PNG", size)
        return np.asarray(mask) > 0


def _by_distance(points, thickness, size):
    """The rule itself, pixel by pixel: the centre is within half the thickness of the line."""

    width, height = size
    xs, ys = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    nearest = np.full((height, width), np.inf)
    line = [(x * width, y * height) for x, y in points]
    for (ax, ay), (bx, by) in zip(line, line[1:] or line, strict=False):
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        along = np.clip(((xs - ax) * dx + (ys - ay) * dy) / length, 0, 1) if length else 0
        nearest = np.minimum(nearest, np.hypot(xs - ax - along * dx, ys - ay - along * dy))
    return nearest <= thickness * min(size) / 2


@pytest.mark.parametrize("size", [(320, 200), (200, 320), (97, 101)])
@pytest.mark.parametrize(
    "points",
    [
        [[0.5, 0.5]],
        [[0.2, 0.5], [0.8, 0.5]],
        [[0.4, 0.1], [0.4, 0.9]],
        [[0.1, 0.2], [0.7, 0.9], [0.9, 0.3], [0.3, 0.35]],
        [[0.0, 0.0], [1.0, 1.0]],
        [[0.501, 0.5], [0.502, 0.5005]],
    ],
)
def test_every_pixel_follows_the_rule(size, points):
    found = _pixels(_drawing(_stroke(points, 0.13)), size)

    assert np.count_nonzero(found != _by_distance(points, 0.13, size)) == 0


def test_an_erase_takes_away_only_what_came_before_it():
    line = [[0.1, 0.5], [0.9, 0.5]]
    hole = _stroke([[0.5, 0.5]], 0.25, "erase")
    size = (200, 200)

    erased = _pixels(_drawing(_stroke(line), hole), size)
    painted_again = _pixels(_drawing(_stroke(line), hole, _stroke([[0.5, 0.5]], 0.05)), size)

    assert erased[100, 30] and not erased[100, 100]
    assert painted_again[100, 100] and not painted_again[100, 90]


def test_a_large_picture_is_drawn_from_the_longest_drawing():
    points = [[round((i % 40) / 40, 3), round(i / 1400, 4)] for i in range(1400)]

    assert _pixels(_drawing(_stroke(points, 0.25)), (4096, 4096)).all()


def test_nothing_painted_is_refused():
    with pytest.raises(ValueError, match="Paint over"):
        draw_mask(_drawing(_stroke([[0.5, 0.5]], 0.1, "erase")), (100, 100))


@pytest.mark.parametrize(
    "value",
    [
        None,
        {"v": 2, "strokes": [_stroke([[0, 0]])]},
        _drawing(),
        _drawing(*[_stroke([[0, 0]])] * (MAX_STROKES + 1)),
        _drawing(_stroke([[0, 0]] * (MAX_POINTS + 1))),
        _drawing(_stroke([[0.12345, 0.12345]] * 1800)),
        _drawing(_stroke([[0, 1.01]])),
        _drawing(_stroke([[0, float("nan")]])),
        _drawing(_stroke([[0, True]])),
        _drawing(_stroke([[0]])),
        _drawing(_stroke([])),
        _drawing(_stroke([[0, 0]], 0)),
        _drawing(_stroke([[0, 0]], 0.3)),
        _drawing(_stroke([[0, 0]], tool="path")),
        _drawing({**_stroke([[0, 0]]), "color": "red"}),
    ],
)
def test_a_drawing_outside_the_limits_is_refused(value):
    with pytest.raises(ValueError):
        checked_drawing(value)
