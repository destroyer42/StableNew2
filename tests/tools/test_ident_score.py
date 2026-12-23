"""LORA-ID-01A: the face identity score, with fake embeddings and a fake detector (no model, no GPU)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src.assets.controlnet_identity import PinnedFile
from tools.qualification.ident_score import __main__ as cli
from tools.qualification.ident_score import models
from tools.qualification.ident_score import score as core

pytestmark = pytest.mark.tool_nightly

A = np.array([1.0, 0.0, 0.0])
B = np.array([0.0, 1.0, 0.0])


def at(cosine: float) -> np.ndarray:
    """An embedding whose similarity to ``A`` is ``cosine``."""
    return np.array([cosine, 0.0, math.sqrt(1.0 - cosine**2)])


def face(embedding, yaw=0.0, size=100.0) -> core.Face:
    return core.Face((10.0, 10.0, 10.0 + size, 10.0 + size), embedding, yaw, 0.0, 0.9)


class Fake:
    """Faces by the red value of the picture's first pixel."""

    def __init__(self, faces: dict[int, list[core.Face]]):
        self.faces = faces

    def __call__(self, image):
        return self.faces.get(int(image[0, 0, 2]), [])


def picture(folder: Path, key: int) -> Path:
    path = folder / f"p{key:03d}.png"
    Image.new("RGB", (200, 200), (key, 0, 0)).save(path)
    return path


def frame(key: int) -> np.ndarray:
    image = np.zeros((200, 200, 3), dtype=np.uint8)
    image[:, :, 2] = key
    return image


def reference() -> core.ReferenceSet:
    return core.ReferenceSet(A, ())


def test_centroid_weighs_every_reference_the_same() -> None:
    centroid = core.centroid_of([A * 5.0, B])
    assert centroid == pytest.approx([2**-0.5, 2**-0.5, 0.0])
    assert core.similarity(A * 3.0, centroid) == pytest.approx(2**-0.5)
    with pytest.raises(ValueError):
        core.centroid_of([A, -A])


@pytest.mark.parametrize(
    ("yaw", "bucket"),
    [
        (0.0, "front"),
        (20.0, "front"),
        (-20.0, "front"),
        (20.1, "three_quarter"),
        (50.0, "three_quarter"),
        (-50.1, "side"),
        (90.0, "side"),
        (90.1, None),
        (-140.0, None),
        (None, None),
        (math.nan, None),
    ],
)
def test_bucket_edges(yaw, bucket) -> None:
    assert core.bucket_of(yaw) == bucket


def test_summaries_stay_per_bucket_with_flags(tmp_path: Path) -> None:
    detector = Fake(
        {
            1: [face(at(0.9))],
            2: [face(at(0.5))],
            3: [face(at(0.7))],
            4: [face(at(0.3), yaw=-35.0)],
            5: [],
            6: [face(at(0.2), size=20.0), face(at(0.8), yaw=70.0)],
            7: [face(at(0.6), yaw=120.0)],
        }
    )
    paths = [picture(tmp_path, key) for key in range(1, 8)]
    crops: list[Image.Image] = []
    report = core.score_images(
        reference(), paths, threshold={"front": 0.6}, detector=detector, crops=crops
    )
    front, three, side = (report["buckets"][name] for name in core.BUCKETS)
    assert (front["n"], front["median"], front["min"]) == (3, 0.7, 0.5)
    assert front["share_under"] == pytest.approx(1 / 3, abs=1e-4)
    assert (three["n"], three["median"], three["share_under"]) == (1, 0.3, None)
    assert (side["n"], side["median"]) == (1, 0.8)  # the bigger of the two faces
    empty, double = report["items"][4], report["items"][5]
    assert empty["flags"] == ["no_face"] and empty["score"] is None and empty["box"] is None
    assert double["flags"] == ["multiple_faces"] and double["box"]["w"] == 100
    assert report["counts"] == {
        "items": 7,
        "no_face": 1,
        "multiple_faces": 1,
        "unbucketed_faces": 1,
    }
    assert len(crops) == 7
    with pytest.raises(ValueError, match="unknown bucket"):
        core.summarise(report["items"], {"profile": 0.5})


def test_no_threshold_gives_no_share(tmp_path: Path) -> None:
    report = core.score_images(reference(), [picture(tmp_path, 1)], detector=Fake({1: [face(A)]}))
    assert report["buckets"]["front"]["share_under"] is None


def test_reference_set_is_built_from_pictures(tmp_path: Path) -> None:
    detector = Fake({1: [face(A)], 2: [face(B, yaw=40.0)]})
    built = core.build_reference_set([picture(tmp_path, 1), picture(tmp_path, 2)], detector)
    assert built.centroid == pytest.approx([2**-0.5, 2**-0.5, 0.0])
    assert [item["bucket"] for item in built.pictures] == ["front", "three_quarter"]


@pytest.mark.parametrize(("faces", "reason"), [([], "no face"), ([face(A), face(B)], "2 faces")])
def test_reference_without_exactly_one_face_is_refused_by_name(tmp_path, faces, reason) -> None:
    path = picture(tmp_path, 3)
    with pytest.raises(core.ReferenceRefused, match=rf"p003\.png: {reason}"):
        core.build_reference_set([path], Fake({3: faces}))


@pytest.mark.parametrize("count", [0, 9])
def test_reference_count_is_one_to_eight(tmp_path, count) -> None:
    paths = [picture(tmp_path, 1)] * count
    with pytest.raises(core.ReferenceRefused, match="1 to 8"):
        core.build_reference_set(paths, Fake({1: [face(A)]}))


def test_sampling_always_keeps_the_last_frame() -> None:
    frames = [frame(i) for i in range(10)]
    assert [i for i, _ in core.sample_frames(frames, 4)] == [0, 4, 8, 9]
    assert [i for i, _ in core.sample_frames(frames, 3)] == [0, 3, 6, 9]
    with pytest.raises(ValueError):
        list(core.sample_frames(frames, 0))


def test_clip_worst_frames_and_drift() -> None:
    # 20 frontal frames falling from 0.90 to 0.71, one three-quarter frame and one with no face.
    faces = {i + 1: [face(at(0.9 - i * 0.01))] for i in range(20)}
    faces[21] = [face(at(0.1), yaw=45.0)]
    frames = [frame(i + 1) for i in range(21)] + [frame(99)]
    report = core.score_clip(reference(), frames, 1, detector=Fake(faces))
    front = report["buckets"]["front"]
    assert [row["frame"] for row in front["worst_frames"]] == [19, 18]
    assert front["drift"]["change"] == pytest.approx(-0.19)
    assert report["buckets"]["three_quarter"]["worst_frames"] == [{"frame": 20, "score": 0.1}]
    assert report["buckets"]["three_quarter"]["drift"] is None
    assert report["buckets"]["side"]["worst_frames"] == []
    ends = report["first_to_last"]
    assert (ends["last_frame"], ends["change"], ends["face_to_face"]) == (21, None, None)
    assert report["counts"]["no_face"] == 1


def test_clip_first_to_last_is_a_change_only_within_one_bucket() -> None:
    detector = Fake({1: [face(A)], 2: [face(at(0.6))], 3: [face(at(0.6), yaw=60.0)]})
    same = core.score_clip(reference(), [frame(1), frame(2)], 1, detector=detector)
    assert same["first_to_last"]["change"] == pytest.approx(-0.4)
    assert same["first_to_last"]["face_to_face"] == pytest.approx(0.6)
    turned = core.score_clip(reference(), [frame(1), frame(3)], 1, detector=detector)
    assert turned["first_to_last"]["change"] is None
    with pytest.raises(ValueError, match="no frames"):
        core.score_clip(reference(), [], 1, detector=detector)


def _pins(tmp_path: Path) -> dict[str, PinnedFile]:
    pins = {}
    (tmp_path / "models" / "buffalo_l").mkdir(parents=True)
    for name, pin in models.pinned_files().items():
        data = name.encode()
        (tmp_path / "models" / pin.relative).write_bytes(data)
        pins[name] = dataclasses.replace(
            pin, sha256=hashlib.sha256(data).hexdigest(), size=len(data)
        )
    return pins


def test_only_the_three_pinned_files_are_loaded() -> None:
    assert set(models.pinned_files()) == {"det_10g.onnx", "w600k_r50.onnx", "1k3d68.onnx"}


def test_missing_or_changed_model_is_refused(tmp_path: Path) -> None:
    pins = _pins(tmp_path)
    assert set(models.verify_models(tmp_path, pins)) == set(pins)
    changed = tmp_path / "models" / pins["w600k_r50.onnx"].relative
    changed.write_bytes(b"x" * pins["w600k_r50.onnx"].size)
    with pytest.raises(models.ModelRefused, match="SHA-256"):
        models.verify_models(tmp_path, pins)
    changed.write_bytes(b"short")
    with pytest.raises(models.ModelRefused, match="size"):
        models.verify_models(tmp_path, pins)
    changed.unlink()
    with pytest.raises(models.ModelRefused, match="missing"):
        models.verify_models(tmp_path, pins)


def test_load_refuses_before_any_library_import(tmp_path: Path) -> None:
    with pytest.raises(models.ModelRefused):
        models.load_detector(tmp_path)


def test_head_angles_of_a_turned_head() -> None:
    points = np.zeros((68, 3))
    for left, right in models._PAIRS:
        points[left], points[right] = (-10.0, 0.0, 0.0), (10.0, 0.0, 0.0)
    points[36:48, 1] = -20.0
    points[48:68, 1] = 20.0
    yaw, pitch = models.head_angles(points)
    assert (yaw, pitch) == pytest.approx((0.0, models.PITCH_OFFSET))
    turn = math.radians(30.0)
    rotation = np.array(
        [[math.cos(turn), 0, -math.sin(turn)], [0, 1, 0], [math.sin(turn), 0, math.cos(turn)]]
    )
    yaw, _ = models.head_angles(points @ rotation.T)
    assert abs(yaw) == pytest.approx(30.0)


def test_cli_writes_report_and_sheet(tmp_path: Path) -> None:
    refs, shots = picture(tmp_path, 1), tmp_path / "shots"
    shots.mkdir()
    picture(shots, 2)
    picture(shots, 3)
    detector = Fake({1: [face(A)], 2: [face(at(0.5))]})
    out = tmp_path / "out"
    argv = ["--reference", str(refs), "--pictures", str(shots), "--out", str(out)]
    assert cli.main([*argv, "--threshold", "front=0.6"], detector=detector) == 0
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["buckets"]["front"]["share_under"] == 1.0
    assert report["counts"]["no_face"] == 1
    assert set(report["models"]) == set(models.pinned_files())
    assert (out / "sheet.png").is_file()
    assert cli.main([*argv, "--threshold", "wide=0.6"], detector=detector) == 2
