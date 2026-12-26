"""EYE-REPAIR-PASS: where the eyes are, which square is enlarged, and what is recorded (CPU, no model or engine)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from src.pipeline.eye_repair import (
    DEFAULT_NEGATIVE,
    DEFAULT_PROMPT,
    REDRAW_SIDE,
    SIDE_VIEW,
    TOO_SMALL,
    FaceEyes,
    cut_eyes,
    eye_arguments,
    eye_box,
    eye_repair_on,
    faces_record,
    result_note,
    second_look,
    square_cut,
)

PICTURE = (1024, 1536)


def _face(
    x: float = 400, y: float = 300, width: float = 200, apart: float = 80, tilt: float = 0
) -> FaceEyes:
    """A face whose eyes sit around (x + width / 2, y + 90)."""

    middle, line = x + width / 2, y + 90
    return FaceEyes(
        box=(x, y, width, width * 1.3),
        score=0.9,
        eyes=((middle - apart / 2, line - tilt / 2), (middle + apart / 2, line + tilt / 2)),
    )


def _large(square: Image.Image) -> Image.Image:
    return square.resize((REDRAW_SIDE, REDRAW_SIDE))


@pytest.mark.parametrize(
    ("face", "box"),
    [
        (_face(), (420, 354, 580, 426)),
        # The eyes' slant does not count, only how far apart they are across.
        (_face(tilt=30), (420, 354, 580, 426)),
        # Never narrower than a quarter of the face to each side.
        (_face(apart=10), (450, 367.5, 550, 412.5)),
    ],
)
def test_the_eye_box_is_measured_from_the_eye_points(face: FaceEyes, box: tuple) -> None:
    assert eye_box(face) == pytest.approx(box)


def test_the_square_holds_the_face_and_sits_lower_than_the_eyes() -> None:
    # Width 160: the side is 2.2 x 160 = 352 and the middle is 0.35 x 160 = 56 below the eyes.
    assert square_cut((420, 354, 580, 426), PICTURE) == (324, 270, 676, 622)


@pytest.mark.parametrize(
    ("box", "picture", "cut"),
    [
        ((0, 0, 160, 72), PICTURE, (0, 0, 352, 352)),
        ((900, 1500, 1020, 1530), PICTURE, (760, 1272, 1024, 1536)),
        ((500, 500, 530, 514), PICTURE, (451, 454, 579, 582)),  # at least 128
        ((100, 100, 500, 280), (600, 480), (60, 0, 540, 480)),  # at most the short side
        ((10, 10, 60, 30), (100, 90), (0, 0, 90, 90)),  # a picture smaller than 128
    ],
)
def test_the_square_stays_inside_the_picture(box: tuple, picture: tuple, cut: tuple) -> None:
    assert square_cut(box, picture) == cut


def test_the_second_look_wins_only_when_it_is_the_same_face() -> None:
    first, cut = (420, 354, 580, 426), (324, 270, 676, 622)
    scale = 352 / REDRAW_SIDE
    # The same eyes, 10 pixels further right, as seen on the enlarged square.
    near = FaceEyes(
        box=(0, 0, 200 / scale, 260 / scale),
        score=0.9,
        eyes=(((470 - 324) / scale, 120 / scale), ((550 - 324) / scale, 120 / scale)),
    )
    box, moved = second_look(first, cut, [near])
    assert moved and box == pytest.approx((430, 354, 590, 426))
    far = FaceEyes(near.box, 0.9, ((0, 1000), (80 / scale, 1000)))
    assert second_look(first, cut, [far]) == (first, False)
    assert second_look(first, cut, []) == (first, False)
    assert second_look(first, cut, [far, near])[1]


@pytest.mark.parametrize(("width", "blur"), [(200, 3), (400, 6)])
def test_only_the_eyes_are_in_the_mask(width: int, blur: int) -> None:
    picture = Image.new("RGB", PICTURE, (90, 90, 90))
    face = _face(300, 300, width, width * 0.4)
    region, crop, record = cut_eyes(picture, face, enlarge=_large, find=lambda _picture: [])
    left, top, right, bottom = (round(value) for value in eye_box(face))
    assert record == {
        "eye_box": [left - 4, top - 4, right + 4, bottom + 4],
        "found_again": False,
        "mask_blur": blur,
    }
    assert region.redraw_size == crop.image.size == crop.mask.size == (1024, 1024)
    painted = np.argwhere(np.asarray(region.mask) > 0)
    assert painted.min(axis=0).tolist() == [top - 4, left - 4]
    assert painted.max(axis=0).tolist() == pytest.approx([bottom + 4, right + 4], abs=1)


def test_the_mask_ends_where_the_enlarged_square_ends() -> None:
    # A small face: the square's side is 128, and the eyes are at the picture's edge.
    face = FaceEyes((0, 0, 41, 50), 0.9, ((0, 2), (40, 2)))
    region, crop, _ = cut_eyes(
        Image.new("RGB", (400, 300)), face, enlarge=_large, find=lambda _picture: []
    )
    left, top, right, bottom = crop.box
    outside = np.asarray(region.mask).copy()
    outside[top:bottom, left:right] = 0
    assert np.asarray(region.mask).any() and not outside.any()


def test_small_faces_and_side_views_are_left_alone_and_named() -> None:
    faces = [
        _face(),
        _face(width=39, apart=20),
        _face(width=40, apart=10),
        _face(width=200, apart=49),
    ]
    assert [face.refusal for face in faces] == [None, TOO_SMALL, None, SIDE_VIEW]
    note = result_note(faces_record(faces))
    assert note == f"eyes left as they were on 2 of 4 faces ({TOO_SMALL}; {SIDE_VIEW})"
    assert result_note(faces_record(faces[:1])) == ""
    assert result_note([]) == "no eyes found, so no eyes were changed"


def test_the_rated_settings_are_the_defaults_and_blank_words_take_the_standard_ones() -> None:
    args = eye_arguments({"enable_eye_pass": True, "adetailer_eyes_prompt": "  "})
    assert (args["ad_prompt"], args["ad_negative_prompt"]) == (DEFAULT_PROMPT, DEFAULT_NEGATIVE)
    assert (args["ad_denoising_strength"], args["ad_steps"], args["ad_cfg_scale"]) == (0.5, 14, 5.5)
    assert (args["ad_sampler"], args["ad_scheduler"]) == ("DPM++ 2M Karras", "Karras")
    own = eye_arguments(
        {"adetailer_eyes_prompt": "green eyes", "adetailer_eyes_negative_prompt": "red"}
    )
    assert (own["ad_prompt"], own["ad_negative_prompt"]) == ("green eyes", "red")
    assert "aged" not in DEFAULT_PROMPT


@pytest.mark.parametrize("section", [None, {}, {"enable_eye_pass": False}, {"enabled": True}])
def test_off_unless_switched_on(section: object) -> None:
    assert not eye_repair_on(section)
