"""FACE-QUALITY-CHECK: the sclera-colour screen on drawn faces (no real pictures)."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from src.review import face_quality as fq

SKIN = (150, 180, 230)  # BGR
LEFT, RIGHT = (140, 180), (260, 180)


def drawn_face(sclera=(245, 245, 245), iris=(200, 120, 40)) -> np.ndarray:
    img = np.full((400, 400, 3), SKIN, np.uint8)
    for cx, cy in (LEFT, RIGHT):
        cv2.ellipse(img, (cx, cy), (30, 10), 0, 0, 360, sclera, -1)
        cv2.circle(img, (cx, cy), 11, iris, -1)
        cv2.circle(img, (cx, cy), 4, (10, 10, 10), -1)
    return img


def yunet_row(conf=0.95) -> np.ndarray:
    row = np.zeros(15, np.float64)
    row[0:4] = (80, 100, 240, 260)
    row[4:6], row[6:8] = (
        RIGHT,
        LEFT,
    )  # YuNet lists the subject's right eye (image left?) in either order
    row[14] = conf
    return row


def test_white_sclera_is_clean() -> None:
    found = fq.assess_face(drawn_face(), yunet_row())
    assert found.assessable and found.flags == ()
    assert found.scores["sclera_colour"] < 0.1


@pytest.mark.parametrize(
    "sclera",
    [(40, 170, 60), (220, 140, 50)],  # green, blue (BGR)
)
def test_coloured_sclera_is_flagged(sclera) -> None:
    found = fq.assess_face(drawn_face(sclera=sclera, iris=sclera), yunet_row())
    assert found.flags == (fq.FLAG_SCLERA_COLOUR,)
    assert found.scores["sclera_colour"] >= fq.SCLERA_FLAG_FRACTION


def test_brown_eyes_with_skin_toned_surround_are_clean() -> None:
    found = fq.assess_face(drawn_face(sclera=(235, 235, 240), iris=(30, 70, 120)), yunet_row())
    assert found.flags == ()


def test_small_face_is_not_assessable_not_clean() -> None:
    row = yunet_row()
    row[4:6], row[6:8] = (210, 180), (190, 180)
    found = fq.assess_face(drawn_face(sclera=(40, 170, 60), iris=(40, 170, 60)), row)
    assert not found.assessable and found.flags == ()


def test_assess_image_uses_detector_and_orders_faces(monkeypatch) -> None:
    class Stub:
        def setInputSize(self, size) -> None:  # noqa: N802
            self.size = size

        def detect(self, image):
            small = yunet_row(0.9)
            big = yunet_row(0.9)
            small[2:4] = (10, 10)
            return 1, np.array([small, big])

    monkeypatch.setattr(fq, "_detector", Stub())
    faces = fq.assess_image(drawn_face(sclera=(40, 170, 60), iris=(40, 170, 60)))
    assert len(faces) == 2 and faces[0].box[2] == 240
    assert all(set(f.flags) <= set(fq.FLAGS) for f in faces)


def test_rejects_non_image() -> None:
    with pytest.raises(ValueError):
        fq.assess_image(np.zeros((4, 4), np.uint8))


def test_real_detector_loads_and_finds_nothing_in_blank_picture() -> None:
    assert fq.assess_image(np.full((200, 200, 3), 128, np.uint8)) == ()
